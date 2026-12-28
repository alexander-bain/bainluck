"""Labeling inbox integration. One server-owned working document per assigned account.

The same transaction stores the ordinary ranking grade and advances completion.
Only owners can change shared settings. No client supplies an earned balance.
"""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Mapping
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, User
from app.routes.admin_utils import account_access_level, account_user_id
from app.services import cu_label_search_local as practice
from app.services import cu_label_terms as terms
from app.services.durable_snapshots import publish_cas_snapshot_in_txn, read_snapshot
from app.utils import cu_label_inbox as inbox
from app.utils.ranking_grade_card import build_ranking_grade
from app.utils import label_ledger as ledger
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.label_batch_mixing import score_labeler_checks
from app.utils.unified_labeling import build_batch_payload, decode_label_grade, summarize_batch_rows

ROOT = inbox.ROOT
SCHEMA = "cu-inbox/v1"
# Closed until a separate storage decision. Only synthetic, isolated tests
# exercise the note-writing path. Neither a client nor an operator can enable it.
_TEXT_STORAGE_APPROVED = False


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def account(request: Request) -> int:
    uid = account_user_id(request)
    if (
        not uid
        or uid < 1
        or account_access_level(request) not in {"labeler", "admin", "owner"}
    ):
        raise HTTPException(403, "Sign in to use your labeling inbox.")
    return uid


async def load(db: AsyncSession, uid: int) -> tuple[dict, int | None]:
    # Balances do not expire. The assignment's expiry is checked separately.
    row = await read_snapshot(
        db, ROOT + str(uid), expected_version=SCHEMA, max_age_s=float("inf")
    )
    if row.missing:
        return inbox.new_book(), None
    if not row.ok or row.envelope is None or row.envelope.identity != ROOT + str(uid):
        raise HTTPException(503, "Labeling progress is unavailable. Try again.")
    return row.envelope.payload, row.generation


async def save(
    db: AsyncSession,
    uid: int,
    book: dict,
    version: int | None,
    now: datetime,
    *,
    helper_only: bool = False,
) -> None:
    # Serialize against account removal. A stale CAS upsert must not recreate a
    # deleted document, even if the answer arrived while deletion was in flight.
    allowed_levels = (
        ["labeler", "admin"]
        if helper_only
        else ["labeler", "owner", "admin"]
    )
    actor = (
        await db.execute(
            select(User.id)
            .where(
                User.id == uid,
                User.deletion_retry_at.is_(None),
                User.access_level.in_(allowed_levels),
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
    if actor is None and helper_only:
        past_user = (
            await db.execute(
                select(User.id)
                .where(
                    User.id == uid,
                    User.deletion_retry_at.is_(None),
                    User.access_level != "owner",
                )
                .with_for_update(read=True)
            )
        ).scalar_one_or_none()
        if past_user is not None:
            has_history = (
                await db.execute(
                    select(RankingGrade.id)
                    .where(RankingGrade.grader == f"user:{uid}")
                    .limit(1)
                )
            ).scalar_one_or_none()
            if has_history is not None:
                actor = past_user
    if actor is None:
        raise HTTPException(409, "This labeling account is unavailable.")
    stamp = max(generation_for(now), (version or 0) + 1)
    snapshot = DurableEnvelope.build(
        identity=ROOT + str(uid),
        schema_version=SCHEMA,
        source="labeling",
        generated_at=now,
        generation=stamp,
        payload=book,
    )
    result = await publish_cas_snapshot_in_txn(
        db, snapshot, expected_generation=version
    )
    if result["status"] == "cas-miss":
        raise HTTPException(409, "Your inbox changed. Refresh to continue.")
    if result["status"] != "ok":
        raise HTTPException(503, "Could not save progress.")


async def enqueue(
    db: AsyncSession, uid: int, tasks: list[inbox.Exercise], *, reserved: set[int]
) -> str:
    """Internal engine call on a trusted, screened round. Caller commits or rolls back."""
    if not _TEXT_STORAGE_APPROVED and any(t.purpose == "words" for t in tasks):
        raise ValueError("Text collection is off.")
    book, version = await load(db, uid)
    now = utc_now()
    batch = inbox.assign(book, uid, tasks, now, reserved=reserved)
    await save(db, uid, book, version, now)
    return batch


async def option(
    db: AsyncSession, request: Request, allowed: list[str] | None
) -> dict | None:
    if account_access_level(request) is None:
        return None
    uid = account(request)
    book, _ = await load(db, uid)
    if not inbox.visible(book, allowed, utc_now()) or not practice.available(
        request, book
    ):
        return None
    details = inbox.spec(book, text_enabled=_TEXT_STORAGE_APPROVED)
    # Reopening the inbox should restore the same breakdown as the last card.
    # round_summary withholds the fact score until the set is complete.
    counts = inbox.round_summary(book)
    completed = counts.pop("done_count")
    return {
        **{
            k: details[k]
            for k in (
                "batch_id",
                "title",
                "short_label",
                "used_for",
                "intro",
                "surface",
                "question_kind",
            )
        },
        "example_count": 0,
        "completed_count": completed,
        "total_items": len(details["real_items"]),
        **(counts if completed else {}),
    }


async def assigned(
    db: AsyncSession, request: Request, batch_id: str, allowed: list[str] | None
) -> tuple[int, dict, int]:
    uid = account(request)
    book, version = await load(db, uid)
    if (
        version is None
        or not inbox.visible(book, allowed, utc_now())
        or book["active"]["batch"] != batch_id
        or not practice.available(request, book)
    ):
        raise HTTPException(404, "No current assignment.")
    return uid, book, version


async def detail(
    db: AsyncSession,
    request: Request,
    batch_id: str,
    allowed: list[str] | None,
    *,
    summary: bool = False,
) -> dict:
    uid, book, _ = await assigned(db, request, batch_id, allowed)
    spec = inbox.spec(book, text_enabled=_TEXT_STORAGE_APPROVED)
    done = set(book["active"]["done"])
    if summary:
        # Never compare other people's answers or expose their private tasks.
        out = summarize_batch_rows(
            batch_id,
            [],
            grader=f"user:{uid}",
            include_all_labelers=False,
            spec_override=spec,
        )
        out.pop("check_score", None)
        out.update(inbox.round_summary(book), used_for=spec["used_for"])
        out["grader_expert"] = account_access_level(request) in {"owner", "admin"}
        out["grader_pool"] = (
            "expert_gold" if out["grader_expert"] else "helper_separate"
        )
        return out
    # No example fallback across categories. A completed check is never reissued.
    result = build_batch_payload(batch_id, completed_keys=done, spec_override=spec)
    result["examples"] = []
    result["used_for"] = spec["used_for"]
    if len(done) == len(spec["real_items"]):
        result["check_score"] = inbox.round_summary(book)["check_score"]
    return result


async def search_preview(
    db: AsyncSession, request: Request, allowed: list[str] | None
) -> dict:
    local = practice.catalog(request)
    if local is None:
        raise HTTPException(404, "Search practice is off.")
    # Never ask the framework to echo rejected input in a validation response.
    if (
        request.url.query
        or request.headers.get("content-type", "").split(";")[0] != "application/json"
    ):
        raise HTTPException(422, "Send only a search preview.")
    try:
        raw = await request.body()
        if len(raw) > 4096:
            raise ValueError
        body = practice.PreviewBody.model_validate_json(raw)
        if not body.query.isprintable():
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Check the search and try again.") from None
    uid, book, _ = await assigned(db, request, body.batch_id, allowed)
    return local.reveal(uid, book, body, utc_now())


async def submit(
    db: AsyncSession, request: Request, body: Any, allowed: list[str] | None
) -> dict:
    uid, book, version = await assigned(db, request, body.batch_id, allowed)
    now = utc_now()
    value = body.answer.strip().lower()
    note = (body.note or "").strip() or None
    if not _TEXT_STORAGE_APPROVED and (note or value == "typed"):
        raise HTTPException(
            422, "Text collection is off. Skip this item or clear the note."
        )
    token = getattr(body, "preview_receipt", None)
    preview = None
    local = None
    if token or value in inbox.MAIN["lookup"] or value == "skip":
        active = book["active"]
        if not 1 <= body.position <= len(active["items"]):
            raise HTTPException(422, "Check the position.")
        item = active["items"][body.position - 1]
        if item["task"]["purpose"] == "lookup":
            local = practice.catalog(request)
            if local is None:
                raise HTTPException(404, "Search practice is off.")
            if value != "skip" and body.item_key not in active["done"]:
                preview = local.verified(
                    uid, body.batch_id, body.item_key, body.position, token, now
                )
    expert = account_access_level(request) in {"admin", "owner"}
    grader = f"user:{uid}"
    try:
        new_grade = inbox.answer(
            book,
            position=body.position,
            key=body.item_key,
            value=value,
            note=note,
            elapsed_ms=body.elapsed_ms,
            now=now,
            preview_receipt=token,
            preview=preview,
            played_reason=getattr(body, "played_reason", None),
        )
    except ValueError:
        # Keep private task validation details out of request error traces.
        raise HTTPException(422, "Check the answer or reload the assignment.") from None
    extra = {}
    task = book["active"]["items"][body.position - 1]["task"]
    if account_access_level(request) == "labeler" and practice.catalog(request) is None:
        plan, _ = await read_plan(db, saving=True)
        now = utc_now()
        day = now.astimezone(inbox.PT).date()
        if ledger.applicable(plan, day):
            if new_grade is not None and value != "skip":
                purpose = task["purpose"]
                checked = purpose == "fact"
                kind = "identity" if checked else purpose
                correct = book["checks"][str(task["refs"][0])] if checked else None
                ledger.record(
                    book,
                    identity=inbox.Exercise.model_validate(task).canonical_id(),
                    kind=kind,
                    correct=correct,
                    now=now,
                    plan=plan,
                    elapsed_ms=body.elapsed_ms,
                )
            if not expert:
                arena_profile = await _load_arena_profile_for_label(db, uid)
                reconciled = _reconcile_personal_summary(book, arena_profile, plan, uid, day)
                if "earning_detail" in reconciled:
                    extra["earning_detail"] = reconciled["earning_detail"]
    if new_grade is not None:
        surface, grade = new_grade
        row_item = book["active"]["items"][body.position - 1]
        try:
            served_card = inbox.Exercise.model_validate(row_item["task"]).item(
                row_item["key"], body.position, row_item["flip"]
            )
            missing_reason = "card_unavailable"
        except Exception:
            served_card = None
            missing_reason = "inbox_task_invalid"
        grade_row = build_ranking_grade(
            slate_id=body.batch_id,
            surface=surface,
            grader=grader,
            expert=expert,
            position=body.position,
            item_key=body.item_key,
            grade=grade,
            note=note,
            graded_at=now,
            served_card=served_card,
            missing_reason=missing_reason,
        )
        await save(db, uid, book, version, now, helper_only=not expert)
        db.add(grade_row)
        try:
            await db.commit()
        except Exception:
            # A database exception may include the private search phrase.
            await db.rollback()
            raise HTTPException(503, "Could not save this answer.") from None
    if local:
        local.finish(uid, body.item_key)
    feedback = None
    if task["purpose"] == "fact" and value != "skip":
        correct = book["checks"][str(task["refs"][0])]
        evidence = "supports" if task["expected"] == "true" else "contradicts"
        feedback = dict(
            is_check=True,
            caught=correct,
            line=(
                ("Correct. " if correct else "Check the source. ")
                + f"The record {evidence} the claim."
            ),
        )
    return dict(
        check_feedback=feedback,
        **extra,
        status="ok",
        batch_id=body.batch_id,
        surface=inbox.SURFACE,
        grader=grader,
        expert=expert,
        item_key=body.item_key,
        position=body.position,
        answer=value,
    )


_SURFACE_TO_LEDGER_KIND = {
    "label_triage": "triage",
    "label_compare": "compare",
    "label_claim": "claim",
    "label_outside_100": "discover",
    "discover": "discover",
    "discover_groupings": "group",
}


def _utc_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return utc_now()


async def _load_arena_profile_with_gen_for_label(
    db: AsyncSession, uid: int, *, fail_closed: bool = False
) -> tuple[dict[str, Any], int | None]:
    """Read unified settlement keys and CAS generation recorded via Access & Invites / Arena."""
    from app.services import taste_arena_service as arena

    try:
        read = await read_snapshot(
            db,
            arena.profile_identity(uid),
            expected_version=arena.PROFILE_SCHEMA_VERSION,
            max_age_s=arena.PROFILE_MAX_AGE_S,
        )
        if read.missing:
            return {}, None
        if read.ok and read.envelope and isinstance(read.envelope.payload, dict):
            return read.envelope.payload, int(read.envelope.generation)
    except Exception:  # noqa: BLE001
        if fail_closed:
            raise HTTPException(
                503, "Could not verify unified payment status. Try again."
            ) from None
        return {}, None
    if fail_closed:
        raise HTTPException(
            503, "Could not verify unified payment status. Try again."
        )
    return {}, None


async def _load_arena_profile_for_label(
    db: AsyncSession, uid: int, *, fail_closed: bool = False
) -> dict[str, Any]:
    """Read unified settlement keys recorded via Access & Invites / Arena."""
    payload, _gen = await _load_arena_profile_with_gen_for_label(
        db, uid, fail_closed=fail_closed
    )
    return payload


def _stamp_legacy_hydrated_plan_snapshot(
    book: dict,
    plan: Mapping[str, Any] | None,
) -> bool:
    """Freeze pre-edit ``plan.start_day`` and ``plan.rates`` onto legacy hydrated payments."""
    if not isinstance(plan, Mapping):
        return False
    start_day = str(plan.get("start_day") or "")
    raw_rates = plan.get("rates")
    kind_rates: dict[str, int] = {}
    if isinstance(raw_rates, Mapping):
        for kind, val in raw_rates.items():
            try:
                kind_rates[str(kind)] = max(
                    0, int((Decimal(str(val)) * 100).to_integral_value())
                )
            except (InvalidOperation, TypeError, ValueError):
                continue
    if not start_day and not kind_rates:
        return False
    changed = False
    for payment in book.get("payments") or []:
        if not isinstance(payment, dict):
            continue
        if not payment.get("closed_day") or "settled_grade_fps" in payment:
            continue
        try:
            rec = int(payment.get("recorded_cents", 0) or 0)
        except (TypeError, ValueError):
            rec = 0
        amt = payment.get("amount")
        try:
            amt_cents = int(amt.get("cents", 0) or 0) if isinstance(amt, dict) else 0
        except (TypeError, ValueError):
            amt_cents = 0
        if rec <= 0 and amt_cents <= 0:
            continue
        if start_day and not payment.get("legacy_plan_start_day"):
            payment["legacy_plan_start_day"] = start_day
            changed = True
        if kind_rates and "legacy_plan_kind_rates" not in payment:
            payment["legacy_plan_kind_rates"] = dict(kind_rates)
            changed = True
    return changed


def _stamp_legacy_hydrated_start_day(book: dict, start_day: str) -> bool:
    """Freeze ``plan.start_day`` onto legacy hydrated Grading payments before edits or new receipts."""
    return _stamp_legacy_hydrated_plan_snapshot(book, {"start_day": start_day})


def _exclude_arena_settled_items(work_book: dict, arena_profile: dict) -> int:
    """Drop post-cutoff Labeling rows already settled via ``/admin/access``; return settled cents."""
    if not arena_profile:
        return 0
    from app.services.helper_payouts import _label_cid_to_grade_key

    settled_ids = {str(x) for x in (arena_profile.get("settled_label_work_ids") or []) if x}
    settled_gkeys = {str(x) for x in (arena_profile.get("settled_grade_keys") or []) if x}
    settled_label_cents = max(0, int(arena_profile.get("arena_settled_label_cents", 0) or 0))
    if not settled_ids and not settled_gkeys:
        return settled_label_cents

    cid_to_gkey = _label_cid_to_grade_key(work_book)
    payments = work_book.get("payments") if isinstance(work_book.get("payments"), list) else []
    last = payments[-1] if payments and isinstance(payments[-1], dict) else {}
    closed_day = str(last.get("closed_day") or "")
    try:
        through_cents = max(0, int(last.get("through_cents", 0) or 0)) if last else 0
    except (TypeError, ValueError):
        through_cents = 0

    def _is_settled(rid: str) -> bool:
        return bool(rid) and (rid in settled_ids or cid_to_gkey.get(rid, "") in settled_gkeys)

    if work_book.get("work"):
        kept_work = []
        for row in work_book["work"]:
            rid = str(row.get("id") or "")
            rday = str(row.get("day") or "")
            # Always keep rows already settled by label-inbox so historical totals stay exact.
            if closed_day and rday and rday <= closed_day:
                kept_work.append(row)
                continue
            if not _is_settled(rid):
                kept_work.append(row)
        work_book["work"] = kept_work

    if work_book.get("credits"):
        kept_credits = []
        running_cents = 0
        for row in work_book["credits"]:
            rid = str(row.get("id") or "")
            try:
                row_cents = max(0, int(row.get("cents", 0) or 0))
            except (TypeError, ValueError):
                row_cents = 0
            running_cents += row_cents
            if through_cents > 0 and running_cents <= through_cents:
                kept_credits.append(row)
                continue
            if not _is_settled(rid):
                kept_credits.append(row)
        work_book["credits"] = kept_credits

    return settled_label_cents


def _partial_arena_label_cents(arena_profile: dict) -> int:
    raw = arena_profile.get("arena_partial_label_by_key")
    if not isinstance(raw, dict):
        return 0
    total = 0
    for val in raw.values():
        try:
            total += max(0, int(val or 0))
        except (TypeError, ValueError):
            continue
    return total


def _apply_arena_settlement_to_summary(
    earned: dict[str, Any],
    arena_profile: dict,
    settled_label_cents: int,
    *,
    work_book: dict | None = None,
    today: Any = None,
) -> None:
    if not isinstance(earned.get("earnings"), dict):
        return
    partial_label_cents = _partial_arena_label_cents(arena_profile)
    if settled_label_cents <= 0 and partial_label_cents <= 0:
        return
    if settled_label_cents > 0:
        earned["earnings"]["all_time"] = {
            "cents": int(earned["earnings"]["all_time"]["cents"]) + settled_label_cents
        }
    if partial_label_cents > 0 and work_book is not None and today is not None:
        from app.services.helper_payouts import _label_cid_to_grade_key

        effective_today = ledger._posting_day(work_book, today)
        effective_today_iso = effective_today.isoformat()
        week_start_iso = (
            effective_today - timedelta(days=effective_today.weekday())
        ).isoformat()
        payments = (
            work_book.get("payments")
            if isinstance(work_book.get("payments"), list)
            else []
        )
        last = payments[-1] if payments and isinstance(payments[-1], dict) else {}
        closed_day = str(last.get("closed_day") or "")
        try:
            through_cents = max(0, int(last.get("through_cents", 0) or 0)) if last else 0
        except (TypeError, ValueError):
            through_cents = 0

        ready_wids: set[str] = set()
        open_wids: set[str] = set()
        week_wids: set[str] = set()
        for r in work_book.get("work") or ():
            if not isinstance(r, dict):
                continue
            rid = str(r.get("id") or "")
            rday = str(r.get("day") or "")
            if not rid or not rday or (closed_day and rday <= closed_day):
                continue
            if rday < effective_today_iso:
                ready_wids.add(rid)
            else:
                open_wids.add(rid)
            if week_start_iso <= rday <= effective_today_iso:
                week_wids.add(rid)

        credit_wids: set[str] = set()
        credit_week_wids: set[str] = set()
        running_cents = 0
        for c in work_book.get("credits") or ():
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "")
            cday = str(c.get("day") or "")
            try:
                ccents = max(0, int(c.get("cents", 0) or 0))
            except (TypeError, ValueError):
                ccents = 0
            running_cents += ccents
            if through_cents > 0 and running_cents <= through_cents:
                continue
            if cid:
                credit_wids.add(cid)
                if week_start_iso <= cday <= effective_today_iso:
                    credit_week_wids.add(cid)

        cid_to_gkey = _label_cid_to_grade_key(work_book)
        gkey_to_cids: dict[str, list[str]] = {}
        for cid, gkey in cid_to_gkey.items():
            gkey_to_cids.setdefault(gkey, []).append(cid)
        raw_by_key = arena_profile.get("arena_partial_label_by_key") or {}
        raw_items = arena_profile.get("arena_partial_label_items") or {}
        ready_partial_cents = 0
        open_partial_cents = 0
        week_partial_cents = 0
        for gkey, raw_val in raw_by_key.items():
            try:
                cval = max(0, int(raw_val or 0))
            except (TypeError, ValueError):
                continue
            if cval <= 0:
                continue
            info = raw_items.get(gkey) if isinstance(raw_items, dict) else None
            wids = set(
                str(w) for w in ((info or {}).get("work_ids") or []) if w
            ) | set(gkey_to_cids.get(str(gkey), ()))
            # Only deduct partials for items actually in this book's unsettled
            # set — pre-plan items belong to Access/Arena and are neither shown
            # nor settled by Grading.
            if ready_wids.intersection(wids) or credit_wids.intersection(wids):
                ready_partial_cents += cval
                if week_wids.intersection(wids) or credit_week_wids.intersection(wids):
                    week_partial_cents += cval
            elif open_wids.intersection(wids):
                open_partial_cents += cval
                if week_wids.intersection(wids):
                    week_partial_cents += cval
        unpaid_partial_cents = ready_partial_cents + open_partial_cents

        if unpaid_partial_cents > 0:
            if isinstance(earned["earnings"].get("unpaid"), dict):
                earned["earnings"]["unpaid"] = {
                    "cents": max(
                        0, int(earned["earnings"]["unpaid"]["cents"]) - unpaid_partial_cents
                    )
                }
            if isinstance(earned["earnings"].get("since_payment"), dict):
                earned["earnings"]["since_payment"] = {
                    "cents": max(
                        0,
                        int(earned["earnings"]["since_payment"]["cents"])
                        - unpaid_partial_cents,
                    )
                }
        if open_partial_cents > 0 and isinstance(earned["earnings"].get("today"), dict):
            earned["earnings"]["today"] = {
                "cents": max(
                    0, int(earned["earnings"]["today"]["cents"]) - open_partial_cents
                )
            }
        if week_partial_cents > 0 and isinstance(earned["earnings"].get("week"), dict):
            earned["earnings"]["week"] = {
                "cents": max(
                    0, int(earned["earnings"]["week"]["cents"]) - week_partial_cents
                )
            }
        if isinstance(earned.get("earning_detail"), dict):
            detail = earned["earning_detail"]
            if unpaid_partial_cents > 0 and isinstance(detail.get("since_payment"), dict):
                detail["since_payment"] = {
                    "cents": max(
                        0, int(detail["since_payment"]["cents"]) - unpaid_partial_cents
                    )
                }
            if ready_partial_cents > 0 and isinstance(detail.get("ready"), dict):
                new_ready = max(0, int(detail["ready"]["cents"]) - ready_partial_cents)
                detail["ready"] = {"cents": new_ready}
                if new_ready == 0 and "settlement_id" in earned:
                    earned["settlement_id"] = None
    arena_payouts = arena_profile.get("recent_payouts") or []
    if arena_payouts and isinstance(arena_payouts[-1], dict) and arena_payouts[-1].get("at"):
        prior_at = earned["earnings"].get("last_paid_at")
        earned["earnings"]["last_paid_at"] = (
            max(prior_at, arena_payouts[-1]["at"]) if prior_at else arena_payouts[-1]["at"]
        )


def _fallback_schedule(book: dict, plan: dict | None) -> dict | None:
    if plan is not None:
        return plan
    schedules = book.get("schedules")
    if isinstance(schedules, dict) and schedules:
        return list(schedules.values())[-1]
    return None


def _reconcile_personal_summary(
    book: dict,
    arena_profile: dict,
    plan: dict | None,
    uid: int,
    today: Any,
    *,
    pre_excluded_settled_cents: int | None = None,
    had_original_work: bool | None = None,
    had_original_credits: bool | None = None,
) -> dict[str, Any]:
    if pre_excluded_settled_cents is None:
        work_book = deepcopy(book)
        settled_label_cents = _exclude_arena_settled_items(work_book, arena_profile)
        orig_work = bool(book.get("work"))
        orig_credits = bool(book.get("credits"))
    else:
        work_book = book
        settled_label_cents = pre_excluded_settled_cents
        orig_work = bool(work_book.get("work")) if had_original_work is None else had_original_work
        orig_credits = bool(work_book.get("credits")) if had_original_credits is None else had_original_credits

    if work_book.get("work") or (
        orig_work and settled_label_cents > 0
    ) or (not orig_credits and ledger.applicable(plan, today)):
        eff_plan = plan if work_book.get("work") else _fallback_schedule(work_book, plan)
        if eff_plan is not None:
            earned = ledger.summary(work_book, uid, "You", today, False, current=eff_plan)
            _apply_arena_settlement_to_summary(
                earned,
                arena_profile,
                settled_label_cents,
                work_book=work_book,
                today=today,
            )
            return earned
    if orig_credits and not work_book.get("credits") and settled_label_cents > 0:
        last = work_book["payments"][-1] if work_book.get("payments") else {}
        prior_through = int(last.get("through_cents", 0) or 0)
        arena_payouts = arena_profile.get("recent_payouts") or []
        paid_candidates = [
            v
            for v in (
                last.get("at"),
                arena_payouts[-1].get("at") if arena_payouts and isinstance(arena_payouts[-1], dict) else None,
            )
            if isinstance(v, str) and v
        ]
        return {
            "earnings": {
                "today": {"cents": 0},
                "week": {"cents": 0},
                "all_time": {"cents": prior_through + settled_label_cents},
                "since_payment": {"cents": 0},
                "unpaid": {"cents": 0},
                "last_paid_at": max(paid_candidates) if paid_candidates else None,
                "by_kind": [],
            }
        }
    return {}


async def _hydrate_stored_grades(
    db: AsyncSession,
    uid: int,
    book: dict,
    plan: dict | None,
    today: Any,
    *,
    settled_grade_keys: set[str] | None = None,
    settled_work_ids: set[str] | None = None,
) -> bool:
    """Replay any stored RankingGrade rows missing from book['work'] (e.g. admin helpers prior to ledger recording)."""
    if not ledger.applicable(plan, today):
        return False
    rows = (
        await db.execute(select(RankingGrade).where(RankingGrade.grader == f"user:{uid}"))
    ).scalars().all()
    if not rows:
        return False
    from app.services.helper_payouts import dedup_surface_family, is_skipped_grade

    rows = sorted(rows, key=lambda r: (_utc_dt(r.graded_at), r.id or 0))
    known_ids = (
        {r["id"] for r in book.get("work", ())}
        | {r["id"] for r in book.get("credits", ())}
        | set(settled_work_ids or ())
        | {
            str(fp)
            for payment in (book.get("payments") or ())
            if isinstance(payment, dict)
            for fp in (payment.get("settled_grade_fps") or ())
            if fp
        }
    )
    skip_grade_keys = set(settled_grade_keys or ())
    signals_by_bkp = {
        (sig.get("batch"), sig.get("key"), sig.get("position")): (cid, sig)
        for cid, sig in (book.get("signals") or {}).items()
    }
    active = book.get("active") or {}
    active_batch = active.get("batch")
    active_by_bkp = {
        (active_batch, item.get("key"), idx + 1): item.get("task")
        for idx, item in enumerate(active.get("items") or [])
    }

    collapsed: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        dkey = (
            dedup_surface_family(row.surface or ""),
            str(row.slate_id or ""),
            str(row.item_key or ""),
        )
        row_is_skip = (
            row.surface == inbox.PASS
            or is_skipped_grade(row.surface or "", str(row.grade or ""), row.served_card_json)
        )
        entry = collapsed.get(dkey)
        if entry is None:
            collapsed[dkey] = {
                "latest": row,
                "earned_at": None if row_is_skip else row.graded_at,
                "first_id": row.id or 0,
            }
        else:
            entry["latest"] = row
            if entry["earned_at"] is None and not row_is_skip:
                entry["earned_at"] = row.graded_at
                entry["first_id"] = row.id or 0

    changed = False
    start_day = (plan or {}).get("start_day") or ""
    closed_day = (book.get("payments") or [{}])[-1].get("closed_day", "")
    has_live_work = bool(book.get("work"))
    ordered_entries = sorted(
        collapsed.values(),
        key=lambda e: (_utc_dt(e["earned_at"] or e["latest"].graded_at), e["first_id"]),
    )
    for entry in ordered_entries:
        row = entry["latest"]
        if row.surface == inbox.PASS or is_skipped_grade(
            row.surface or "", str(row.grade or ""), row.served_card_json
        ):
            continue
        earned_at = entry["earned_at"] or row.graded_at
        if skip_grade_keys:
            from app.services.helper_payouts import canonical_grade_key

            if canonical_grade_key(row.surface, row.slate_id or "", row.item_key or "") in skip_grade_keys:
                continue
        row_day = _utc_dt(earned_at).astimezone(inbox.PT).date().isoformat()
        if start_day and row_day < start_day:
            continue
        if closed_day and row_day <= closed_day:
            # Already settled through `closed_day` (`recorded_cents` carries the total).
            continue
        card = row.served_card_json if isinstance(row.served_card_json, dict) else {}
        kind: str | None = None
        identity: str | None = None
        correct: bool | None = None
        catch: dict | None = None

        if row.surface in {inbox.SURFACE, inbox.PLAYED_UP, inbox.PLAYED_DOWN}:
            if has_live_work:
                # Live submit() already recorded this helper's inbox answers under their
                # canonical task ids; finished assignments must not replay under fallback ids.
                continue
            bkp = (row.slate_id, row.item_key, row.position)
            if bkp in signals_by_bkp:
                cid, sig = signals_by_bkp[bkp]
                purpose = sig.get("purpose")
                kind = "identity" if purpose == "fact" else purpose
                identity = cid
            elif bkp in active_by_bkp and active_by_bkp[bkp]:
                task = active_by_bkp[bkp]
                purpose = task.get("purpose")
                kind = "identity" if purpose == "fact" else purpose
                identity = inbox.Exercise.model_validate(task).canonical_id()
                if purpose == "fact" and task.get("refs"):
                    correct = book.get("checks", {}).get(str(task["refs"][0]))
            else:
                if row.surface in {inbox.PLAYED_UP, inbox.PLAYED_DOWN}:
                    kind = "played"
                else:
                    ck = card.get("kind")
                    if ck == "compare_pair":
                        layout = (card.get("card_b") or {}).get("layout")
                        kind = "visual" if layout == "bars" else "search"
                    elif ck == "claim_truth":
                        kind = "identity"
                        mid = card.get("market_id")
                        if mid is not None:
                            correct = book.get("checks", {}).get(str(mid))
                    elif ck == "keep_fix_drop":
                        kind = "group"
                    elif ck == "assigned_card":
                        kind = "lookup" if row.grade in ("fits", "nothing", "miss") else "words"
                identity = inbox.fingerprint([row.surface, row.slate_id, row.item_key])
        else:
            card_kind = card.get("kind") if isinstance(card.get("kind"), str) else None
            kind = ledger.BY_KIND.get(card_kind or "") or _SURFACE_TO_LEDGER_KIND.get(row.surface)
            identity = inbox.fingerprint([row.surface, row.slate_id, row.item_key])
            decoded = decode_label_grade(row.surface, row.grade, item_kind=card_kind)
            if decoded == "skip":
                continue
            if decoded in {"fix", "drop"} and row.note and row.note.strip() and row.id is not None:
                catch = dict(grade=row.id, answer=decoded)
            if card.get("check_kind") in {"planted", "known_clean"}:
                facts = score_labeler_checks({row.item_key: decoded}, {row.item_key: card})
                correct = bool(
                    facts["planted_caught"]
                    or (facts["known_clean_seen"] and not facts["false_alarms"])
                )

        if not kind or kind not in (plan or {}).get("rates", {}) or not identity or identity in known_ids:
            continue
        try:
            if ledger.record(
                book,
                identity=identity,
                kind=kind,
                correct=correct,
                now=_utc_dt(earned_at),
                plan=plan,
                elapsed_ms=None,
                catch=catch,
            ):
                known_ids.add(identity)
                changed = True
        except ValueError:
            continue
    return changed


async def helper_accounts(db: AsyncSession) -> AsyncIterator[tuple[int, str, bool]]:
    """Include previous graders for history. Only current labelers can take new sets."""
    grader_rows = (
        await db.execute(
            select(RankingGrade.grader)
            .where(RankingGrade.grader.like("user:%"))
            .distinct()
        )
    ).scalars().all()
    graded_uids = {int(g[5:]) for g in grader_rows if g[5:].isdigit()}
    condition = (
        or_(User.access_level == "labeler", User.id.in_(graded_uids))
        if graded_uids
        else User.access_level == "labeler"
    )
    stmt = (
        select(User.id, User.display_name, User.access_level)
        .where(
            User.deletion_retry_at.is_(None),
            User.access_level != "owner",
            condition,
        )
        .order_by(User.id)
    )
    for uid, name, role in (await db.execute(stmt)).all():
        label = (name or "").strip()
        display = (
            f"{label} · {uid}" if label and "@" not in label else f"Reviewer {uid}"
        )
        yield uid, display, role == "labeler"


async def report(
    db: AsyncSession, request: Request, *, personal_only: bool = False
) -> dict:
    uid = account(request)
    today = utc_now().astimezone(inbox.PT).date()
    book, _ = await load(db, uid)
    personal = inbox.progress(book, uid, "You", today)
    role = account_access_level(request)
    local = practice.catalog(request) is not None
    if role in {"labeler", "admin"} and not local:
        plan, _ = await read_plan(db)
        arena_profile = await _load_arena_profile_for_label(db, uid)
        personal_book = deepcopy(book)
        settled_label_cents = _exclude_arena_settled_items(personal_book, arena_profile)
        await _hydrate_stored_grades(
            db,
            uid,
            personal_book,
            plan,
            today,
            settled_grade_keys=set(arena_profile.get("settled_grade_keys") or ()),
            settled_work_ids=set(arena_profile.get("settled_label_work_ids") or ()),
        )
        if personal_book.get("work") or book.get("work") or book.get("credits") or (
            not book["credits"] and ledger.applicable(plan, today)
        ):
            reconciled = _reconcile_personal_summary(
                personal_book,
                arena_profile,
                plan,
                uid,
                today,
                pre_excluded_settled_cents=settled_label_cents,
                had_original_work=bool(book.get("work")),
                had_original_credits=bool(book.get("credits")),
            )
            if reconciled:
                personal.update(reconciled)
    # Avoid reading other accounts at all on the personal screen. Local
    # practice also stays private when an older client omits the flag.
    if personal_only or local:
        return dict(personal=personal, helpers=[])
    helpers = []
    extra = {}
    if role == "owner":
        plan, generation = await read_plan(db)
        extra["plan_editor"] = terms.plan_editor(generation, plan)
        async for other, label, can_assign in helper_accounts(db):
            if other == uid:
                continue
            book, version = await load(db, other)
            summary = inbox.progress(book, other, label, today, can_record=True)
            summary["terms_editor"] = terms.editor(other, label, book, version)
            if can_assign:
                summary["guess_ideas"] = ideas_editor(other, label, book, version)
            work_book = deepcopy(book)
            arena_profile = await _load_arena_profile_for_label(db, other)
            settled_label_cents = _exclude_arena_settled_items(work_book, arena_profile)
            await _hydrate_stored_grades(
                db,
                other,
                work_book,
                plan,
                today,
                settled_grade_keys=set(arena_profile.get("settled_grade_keys") or ()),
                settled_work_ids=set(arena_profile.get("settled_label_work_ids") or ()),
            )
            if work_book.get("work") or (
                not work_book["credits"] and ledger.applicable(plan, today)
            ):
                earned = ledger.summary(work_book, other, label, today, True, current=plan)
                _apply_arena_settlement_to_summary(
                    earned,
                    arena_profile,
                    settled_label_cents,
                    work_book=work_book,
                    today=today,
                )
                if book.get("work"):
                    earned["catches"] = await _pending_notes(db, other, earned["catches"])
                else:
                    # Past non-ledger grades stay read-only; no catch rows to confirm.
                    earned["catches"] = []
                    if isinstance(earned.get("earning_detail"), dict):
                        earned["earning_detail"]["pending_catches"] = 0
                summary.update(earned)
            helpers.append(summary)
    return dict(personal=personal, helpers=helpers, **extra)


def ideas_editor(uid: int, label: str, book: dict, version: int | None) -> dict:
    active = book.get("guess_ideas") is True
    return dict(
        active=active,
        revision=inbox.fingerprint(["guess-ideas/v1", uid, label, version, active]),
    )


async def assign_ideas(
    db: AsyncSession, owner: int, revision: str, active: bool
) -> dict:
    """Only change the selected account's assignment. Preserve its history."""
    async for uid, label, _ in helper_accounts(db):
        if uid == owner:
            continue
        book, version = await load(db, uid)
        editor = ideas_editor(uid, label, book, version)
        if not hmac.compare_digest(editor["revision"], revision):
            continue
        target = (
            await db.execute(
                select(User.id)
                .where(
                    User.id == uid,
                    User.access_level == "labeler",
                    User.deletion_retry_at.is_(None),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if target is None:
            break
        await save(db, uid, {**book, "guess_ideas": active}, version, utc_now(), helper_only=True)
        await commit_answer(db)
        return {"status": "ok"}
    raise HTTPException(409, "Assignment changed. Refresh and try again.")


async def save_terms(db: AsyncSession, request: Request, owner: int) -> dict:
    """Save an exact draft after the route authenticates the owner's account."""
    revision, values = await terms.read_draft(request)
    stale = HTTPException(
        409, "Settings changed. Refresh and try again.", headers=terms.PRIVATE_HEADERS
    )
    async for uid, label, _ in helper_accounts(db):
        if uid == owner:
            continue
        book, version = await load(db, uid)
        if not hmac.compare_digest(
            terms.editor(uid, label, book, version)["revision"], revision
        ):
            continue
        try:
            await save(
                db,
                uid,
                {**book, "terms_draft": values},
                version,
                utc_now(),
                helper_only=True,
            )
            await db.commit()
        except Exception as exc:
            # Database errors can carry the snapshot as a bound parameter.
            try:
                await db.rollback()
            except Exception:
                raise HTTPException(
                    503, "Could not save draft settings.", headers=terms.PRIVATE_HEADERS
                ) from None
            if isinstance(exc, HTTPException) and exc.status_code == 409:
                raise stale from None
            raise HTTPException(
                503, "Could not save draft settings.", headers=terms.PRIVATE_HEADERS
            ) from None
        return {"status": "ok"}
    raise stale


async def record_paid(db: AsyncSession, owner: int, receipt: str) -> dict[str, str]:
    from app.services import taste_arena_service as arena
    from app.services.helper_payouts import _label_cid_to_grade_key

    now = utc_now()
    today = now.astimezone(inbox.PT).date()
    plan, _ = await read_plan(db)
    async for uid, label, _ in helper_accounts(db):
        if uid == owner:
            continue
        book, version = await load(db, uid)
        work_book = deepcopy(book)
        arena_profile, arena_gen = await _load_arena_profile_with_gen_for_label(
            db, uid, fail_closed=True
        )
        _exclude_arena_settled_items(work_book, arena_profile)
        await _hydrate_stored_grades(
            db,
            uid,
            work_book,
            plan,
            today,
            settled_grade_keys=set(arena_profile.get("settled_grade_keys") or ()),
            settled_work_ids=set(arena_profile.get("settled_label_work_ids") or ()),
        )
        try:
            if work_book.get("work"):
                changed = ledger.settle(
                    work_book, uid, label, receipt, owner, now, current=plan
                )
            else:
                changed = inbox.settle(work_book, uid, label, receipt, owner, now)
        except ValueError:
            continue
        if changed:
            payment_rec = deepcopy(work_book["payments"][-1])
            closed_day = str(payment_rec.get("closed_day") or "")
            settled_fps: list[str] = []
            if closed_day and work_book.get("work"):
                settled_fps = sorted(
                    str(r["id"])
                    for r in work_book["work"]
                    if isinstance(r, dict)
                    and r.get("id")
                    and str(r.get("day") or "") <= closed_day
                )
            payment_rec["settled_grade_fps"] = settled_fps
            if settled_fps:
                settled_fp_set = set(settled_fps)
                cid_to_gkey = _label_cid_to_grade_key(work_book)
                settled_gkey_matches = {cid_to_gkey[wid] for wid in settled_fps if wid in cid_to_gkey}
                raw_partial_items = arena_profile.get("arena_partial_label_items")
                raw_partial_by_key = arena_profile.get("arena_partial_label_by_key")
                matched_partials: dict[str, tuple[int, list[str]]] = {}
                if isinstance(raw_partial_items, dict):
                    for gkey, info in raw_partial_items.items():
                        if not isinstance(info, dict):
                            continue
                        wids = [str(w) for w in (info.get("work_ids") or []) if w]
                        if gkey in settled_gkey_matches or settled_fp_set.intersection(wids):
                            try:
                                cval = max(0, int(info.get("cents", 0) or 0))
                            except (TypeError, ValueError):
                                cval = 0
                            if cval > 0:
                                matched_partials[str(gkey)] = (cval, wids)
                if isinstance(raw_partial_by_key, dict):
                    for gkey, raw_c in raw_partial_by_key.items():
                        if gkey in matched_partials:
                            continue
                        if gkey in settled_gkey_matches:
                            try:
                                cval = max(0, int(raw_c or 0))
                            except (TypeError, ValueError):
                                cval = 0
                            if cval > 0:
                                matched_partials[str(gkey)] = (cval, [])
                if matched_partials:
                    already_paid_partial = sum(v[0] for v in matched_partials.values())
                    if isinstance(payment_rec.get("amount"), dict):
                        payment_rec["amount"] = {
                            "cents": max(
                                0, int(payment_rec["amount"].get("cents", 0)) - already_paid_partial
                            )
                        }
                    if "recorded_cents" in payment_rec:
                        payment_rec["recorded_cents"] = max(
                            0, int(payment_rec.get("recorded_cents", 0)) - already_paid_partial
                        )
                    updated_arena = arena._normalize_profile(
                        deepcopy(arena_profile), today_str=today.isoformat()
                    )
                    p_by_key = dict(updated_arena.get("arena_partial_label_by_key") or {})
                    p_items = dict(updated_arena.get("arena_partial_label_items") or {})
                    booked = dict(updated_arena.get("booked_extra_rates") or {})
                    s_keys = set(updated_arena.get("settled_grade_keys") or [])
                    s_wids = set(updated_arena.get("settled_label_work_ids") or [])
                    for gkey, (_cval, wids) in matched_partials.items():
                        p_by_key.pop(gkey, None)
                        p_items.pop(gkey, None)
                        booked.pop(gkey, None)
                        s_keys.add(gkey)
                        s_wids.update(wids)
                    updated_arena["arena_partial_label_by_key"] = p_by_key
                    updated_arena["arena_partial_label_items"] = p_items
                    updated_arena["booked_extra_rates"] = booked
                    updated_arena["settled_grade_keys"] = sorted(s_keys)
                    updated_arena["settled_label_work_ids"] = sorted(s_wids)
                    updated_arena["arena_settled_label_cents"] = (
                        int(updated_arena.get("arena_settled_label_cents", 0) or 0)
                        + already_paid_partial
                    )
                    arena_env = DurableEnvelope.build(
                        identity=arena.profile_identity(uid),
                        schema_version=arena.PROFILE_SCHEMA_VERSION,
                        payload=updated_arena,
                        generated_at=now,
                        generation=arena._next_generation(arena_gen, now),
                        source="taste_arena",
                    )
                    cas_res = await publish_cas_snapshot_in_txn(
                        db, arena_env, expected_generation=arena_gen
                    )
                    if cas_res["status"] != "ok":
                        await db.rollback()
                        raise HTTPException(
                            503,
                            "Could not sync partial payment settlement. Refresh and try again.",
                        )
            if plan:
                _stamp_legacy_hydrated_plan_snapshot(book, plan)
            book.setdefault("payments", []).append(payment_rec)
            await save(db, uid, book, version, now, helper_only=True)
            await commit_answer(db)
        return {"status": "ok"}
    raise HTTPException(
        409, "Balance changed. Refresh and confirm the current balance."
    )


async def prepare(
    db: AsyncSession,
    uid: int,
    pool: list[inbox.Exercise],
    *,
    reserved: set[int],
    allowed: list[str] | None,
) -> str | None:
    """Internal producer. Inputs stay on the server. Caller controls transaction."""
    book, version = await load(db, uid)
    now = utc_now()
    if not _TEXT_STORAGE_APPROVED:
        pool = [task for task in pool if task.purpose != "words"]
    tasks = inbox.followup(book, pool, now, reserved=reserved, allowed=allowed)
    batch = inbox.assign(book, uid, tasks, now, reserved=reserved) if tasks else None
    if batch:
        await save(db, uid, book, version, now)
    return batch


async def review(db: AsyncSession, uid: int, *, offline_first=None) -> dict:
    """Internal replay, exactly one account. No user text returned or sent to a model.

    offline_first is a local function of (query, category) over a pinned public
    catalog. The expected ID is never supplied to it. Caller owns the transaction.
    """
    from app.utils import cu_label_learning as learn

    book, version = await load(db, uid)
    if version is None:
        raise ValueError("No inbox to review")
    now = utc_now()
    before = inbox.fingerprint(book)
    complete = {x["id"] for x in book["effects"] if x["stage"] == "verified"}
    actions = learn.work(book)
    hits = tried = 0
    for job in actions:
        cid = job["id"]
        if offline_first is None or job["action"] != "replay_query" or cid in complete:
            continue
        row = book["signals"][cid]
        query = select(RankingGrade.note).where(
            RankingGrade.slate_id == row["batch"],
            RankingGrade.grader == f"user:{uid}",
            RankingGrade.position == row["position"],
            RankingGrade.surface == inbox.SURFACE,
            RankingGrade.item_key == row["key"],
            RankingGrade.grade == inbox.grade_code("words", "typed")[1],
        )
        notes = (await db.execute(query)).scalars().all()
        if len(notes) != 1 or not notes[0]:
            raise ValueError("Unverified query source")
        result = offline_first(notes[0], row["category"])
        if result is not None and (type(result) is not int or result < 1):
            raise ValueError("Invalid replay")
        correct = result == row["refs"][0]
        hits += correct
        tried += 1
        outcome = "found its target first" if correct else "missed its target"
        book["effects"].append(
            dict(
                id=cid,
                stage="verified",
                text=f"Your search {outcome} in an offline test.",
            )
        )
    trials = {key: learn.verdict(book, key) for key in book["trials"]}
    proposals = learn.propose(book, now.astimezone(inbox.PT).date())
    if before != inbox.fingerprint(book):
        await save(db, uid, book, version, now)
    return dict(
        actions=actions,
        trials=trials,
        proposed=proposals,
        searches=dict(first=hits, tested=tried),
        lookup=learn.lookup_counts(book),
        played=learn.played_digest(book, now.astimezone(inbox.PT).date()),
    )


_PLAN_KEY = "label-inbox:shared-terms"
_PLAN_VERSION = "label-plan/v1"


async def read_plan(
    db: AsyncSession, *, writing: bool = False, saving: bool = False
) -> tuple[dict | None, int | None]:
    # Serialize plan changes with answers, including the first time an owner
    # activates the schedule. Different helpers can still answer concurrently.
    if writing or saving:
        await db.execute(
            select(User.id)
            .where(User.access_level == "owner")
            .order_by(User.id)
            .with_for_update(read=not writing)
        )
    row = await read_snapshot(
        db, _PLAN_KEY, expected_version=_PLAN_VERSION, max_age_s=float("inf")
    )
    if row.missing:
        return None, None
    if (
        not row.ok
        or row.envelope is None
        or row.envelope.identity != _PLAN_KEY
        or not terms.valid_plan(row.envelope.payload)
    ):
        raise HTTPException(
            503, "Earnings settings are unavailable.", headers=terms.PRIVATE_HEADERS
        )
    return row.envelope.payload, row.generation


async def save_plan(db: AsyncSession, request: Request) -> dict:
    revision, values = await terms.read_draft(request, shared=True)
    before, version = await read_plan(db, writing=True)
    stale = HTTPException(
        409, "Settings changed. Refresh and try again.", headers=terms.PRIVATE_HEADERS
    )
    if not hmac.compare_digest(
        terms.plan_editor(version, before)["revision"], revision
    ):
        raise stale
    now = utc_now()
    envelope = DurableEnvelope.build(
        identity=_PLAN_KEY,
        schema_version=_PLAN_VERSION,
        source="labeling",
        generated_at=now,
        generation=max(generation_for(now), (version or 0) + 1),
        payload=values,
    )
    result = await publish_cas_snapshot_in_txn(
        db, envelope, expected_generation=version
    )
    if result["status"] == "cas-miss":
        raise stale
    if result["status"] != "ok":
        raise HTTPException(
            503, "Could not save the settings.", headers=terms.PRIVATE_HEADERS
        )
    if before is not None and (
        values.get("start_day") != before.get("start_day")
        or values.get("rates") != before.get("rates")
    ):
        async for uid, _label, _can_assign in helper_accounts(db):
            helper_book, helper_ver = await load(db, uid)
            if _stamp_legacy_hydrated_plan_snapshot(helper_book, before):
                await save(db, uid, helper_book, helper_ver, now, helper_only=True)
    await commit_answer(db)
    return {"status": "ok"}


async def commit_answer(db: AsyncSession) -> None:
    try:
        await db.commit()
    except Exception:
        # Database exception text can contain private bound parameters.
        raise HTTPException(
            503, "Could not save. Refresh and try again.", headers=terms.PRIVATE_HEADERS
        ) from None


async def _pending_notes(db, uid, cards):
    # Do not copy notes into a second store. Reuse the exact saved grade.
    if not cards:
        return []
    rows = (
        await db.execute(
            select(RankingGrade.id, RankingGrade.note).where(
                RankingGrade.grader == f"user:{uid}",
                RankingGrade.expert.is_(False),
                RankingGrade.id.in_([x["grade"] for x in cards]),
            )
        )
    ).all()
    notes = {key: text for key, text in rows if text and text.strip()}
    return [
        dict(
            receipt=x["receipt"],
            answer=x["answer"],
            kind=x["kind"],
            day=x["day"],
            note=notes[x["grade"]],
        )
        for x in cards
        if x["grade"] in notes
    ]


async def confirm_catch(db: AsyncSession, owner: int, receipt: str) -> dict:
    async for uid, _, _ in helper_accounts(db):
        if uid == owner:
            continue
        book, version = await load(db, uid)
        now = utc_now()
        try:
            changed = ledger.confirm(book, uid, receipt, now)
        except ValueError:
            continue
        if changed:
            await save(db, uid, book, version, now, helper_only=True)
            await commit_answer(db)
        return {"status": "ok"}
    raise HTTPException(409, "Review unavailable. Refresh the list.")


async def ordinary_credit(db, request, body, item, grade) -> dict:
    """Called only after validating the offered item. Both writes commit together."""
    if (
        account_access_level(request) != "labeler"
        or practice.catalog(request) is not None
    ):
        return {}
    uid = account(request)
    plan, _ = await read_plan(db, saving=True)
    now = utc_now()
    today = now.astimezone(inbox.PT).date()
    if not ledger.applicable(plan, today):
        return {}
    book, version = await load(db, uid)
    prior = (
        await db.execute(
            select(RankingGrade.id)
            .where(
                RankingGrade.grader == grade.grader,
                RankingGrade.slate_id == grade.slate_id,
                RankingGrade.surface == grade.surface,
                RankingGrade.item_key == grade.item_key,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if prior is None:
        answer = body.answer.strip().lower()
        kind = ledger.BY_KIND.get(item.get("kind"))
        if not kind or kind not in plan["rates"]:
            # The validated answer still belongs on the grade, even when
            # bookkeeping has no mapping for a newly offered kind.
            receipt = ledger.summary(book, uid, "You", today, False, current=plan)
            return {
                "earning_detail": dict(receipt["earning_detail"], missing_rate=True)
            }
        correct = None
        if item.get("check_kind") in {"planted", "known_clean"}:
            facts = score_labeler_checks({body.item_key: answer}, {body.item_key: item})
            correct = bool(
                facts["planted_caught"]
                or (facts["known_clean_seen"] and not facts["false_alarms"])
            )
        # Preserve the original note on the grade, never in the earnings snapshot.
        catch = None
        if answer in {"fix", "drop"} and grade.note:
            db.add(grade)
            await db.flush()
            catch = dict(grade=grade.id, answer=answer)
        identity = inbox.fingerprint([grade.surface, grade.slate_id, grade.item_key])
        if not book.get("work") and plan:
            _stamp_legacy_hydrated_plan_snapshot(book, plan)
        if ledger.record(
            book,
            identity=identity,
            kind=kind,
            correct=correct,
            now=now,
            plan=plan,
            elapsed_ms=body.elapsed_ms,
            catch=catch,
        ):
            await save(db, uid, book, version, now, helper_only=True)
    arena_profile = await _load_arena_profile_for_label(db, uid)
    reconciled = _reconcile_personal_summary(book, arena_profile, plan, uid, today)
    info = reconciled if "earning_detail" in reconciled else ledger.summary(book, uid, "You", today, False, current=plan)
    return {"earning_detail": info["earning_detail"]}
