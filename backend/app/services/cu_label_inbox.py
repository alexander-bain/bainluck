"""Labeling inbox integration. One server-owned working document per assigned account.

The same transaction stores the ordinary ranking grade and advances completion.
Only owners can draft private settings. No client supplies an earned balance.
"""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, User
from app.routes.admin_utils import account_access_level, account_user_id
from app.services import cu_label_search_local as practice
from app.services import cu_label_terms as terms
from app.services.durable_snapshots import publish_cas_snapshot_in_txn, read_snapshot
from app.utils import cu_label_inbox as inbox
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.unified_labeling import build_batch_payload, summarize_batch_rows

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
    actor = (
        await db.execute(
            select(User.id)
            .where(
                User.id == uid,
                User.deletion_retry_at.is_(None),
                User.access_level.in_(
                    ["labeler"] if helper_only else ["labeler", "owner", "admin"]
                ),
            )
            .with_for_update(read=True)
        )
    ).scalar_one_or_none()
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
    if new_grade is not None:
        surface, grade = new_grade
        await save(db, uid, book, version, now)
        db.add(
            RankingGrade(
                slate_id=body.batch_id,
                surface=surface,
                grader=grader,
                expert=expert,
                position=body.position,
                item_key=body.item_key,
                grade=grade,
                note=note,
                graded_at=now,
            )
        )
        try:
            await db.commit()
        except Exception:
            # A database exception may include the private search phrase.
            await db.rollback()
            raise HTTPException(503, "Could not save this answer.") from None
    if local:
        local.finish(uid, body.item_key)
    feedback = None
    task = book["active"]["items"][body.position - 1]["task"]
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
        status="ok",
        batch_id=body.batch_id,
        surface=inbox.SURFACE,
        grader=grader,
        expert=expert,
        item_key=body.item_key,
        position=body.position,
        answer=value,
    )


async def helper_accounts(db: AsyncSession):
    stmt = (
        select(User.id, User.display_name)
        .where(User.access_level == "labeler", User.deletion_retry_at.is_(None))
        .order_by(User.id)
    )
    for uid, name in (await db.execute(stmt)).all():
        label = (name or "").strip()
        yield uid, (
            f"{label} · {uid}" if label and "@" not in label else f"Reviewer {uid}"
        )


async def report(
    db: AsyncSession, request: Request, *, personal_only: bool = False
) -> dict:
    uid = account(request)
    today = utc_now().astimezone(inbox.PT).date()
    book, _ = await load(db, uid)
    personal = inbox.progress(book, uid, "You", today)
    # Avoid reading other accounts at all on the personal screen. Local
    # practice also stays private when an older client omits the flag.
    if personal_only or practice.catalog(request) is not None:
        return dict(personal=personal, helpers=[])
    helpers = []
    if account_access_level(request) == "owner":
        async for other, label in helper_accounts(db):
            if other == uid:
                continue
            book, version = await load(db, other)
            summary = inbox.progress(book, other, label, today, can_record=True)
            summary["terms_editor"] = terms.editor(other, label, book, version)
            helpers.append(summary)
    return dict(personal=personal, helpers=helpers)


async def save_terms(db: AsyncSession, request: Request, owner: int) -> dict:
    """Save an exact draft after the route authenticates the owner's account."""
    revision, values = await terms.read_draft(request)
    stale = HTTPException(
        409, "Settings changed. Refresh and try again.", headers=terms.PRIVATE_HEADERS
    )
    async for uid, label in helper_accounts(db):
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
    now = utc_now()
    async for uid, label in helper_accounts(db):
        if uid == owner:
            continue
        book, version = await load(db, uid)
        try:
            changed = inbox.settle(book, uid, label, receipt, owner, now)
        except ValueError:
            continue
        if changed:
            await save(db, uid, book, version, now, helper_only=True)
            await db.commit()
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
