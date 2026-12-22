"""Private pre-publication grading (857 A). No game readers or schedule writes."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, User
from app.routes import admin_utils
from app.services import cu_label_inbox as inbox
from app.utils import game_cards_label_batch as game
from app.utils import unified_labeling as labels
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.label_inbox_order import DRAFTS as PREFIX
from app.utils.ranking_grade_card import build_ranking_grade

SURFACE = "label_private_draft"
VERSION = "private-drafts/v1"
ARCHIVE_VERSION = "private-drafts-archive/v1"
ARCHIVE_BATCH_SIZE = 50
PRIVATE = {"Cache-Control": "private, no-store"}
MAX_BYTES = 1024 * 1024


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Line(_Input):
    label: str = Field(min_length=1, max_length=240)
    percent: int | None = Field(None, ge=0, le=100)
    display_value: str | None = Field(None, min_length=1, max_length=18)

    @model_validator(mode="after")
    def one_value(self):
        if self.percent is not None and self.display_value is not None:
            raise ValueError("Choose one representation.")
        return self


class Card(_Input):
    prompt_text: str = Field(min_length=1, max_length=500)
    sub_text: str = Field("", max_length=700)
    category: str = Field("", max_length=60)
    date_line: str = Field("", max_length=80)
    preview_rows: list[Line] = Field(default_factory=list, max_length=12)
    footer_note: str | None = Field(None, max_length=600)
    layout: Literal["rows", "binary"] | None = None
    source: Literal["guess", "discover"] | None = None

    @model_validator(mode="after")
    def check_layout(self):
        if self.layout == "binary":
            if len(self.preview_rows) != 2:
                raise ValueError("Binary cards require exactly two rows.")
            first, second = self.preview_rows
            if (first.percent is not None, first.display_value is not None) != (
                second.percent is not None,
                second.display_value is not None,
            ):
                raise ValueError("Binary rows must use the same representation.")
        return self


class Draft(_Input):
    model_config = ConfigDict(str_strip_whitespace=False)
    draft_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,119}$")
    card: Card


class Batch(_Input):
    model_config = ConfigDict(str_strip_whitespace=False)
    batch_id: str = Field(pattern=r"^label-drafts-[a-z0-9][a-z0-9_-]{0,49}$")
    drafts: list[Draft] = Field(min_length=1, max_length=500)


def designated(uid: int) -> bool:
    # The existing built-in owner is narrower than the configurable roles.
    return admin_utils.DEFAULT_ADMIN_USER_IDS == {uid}


def _owner() -> int:
    ids = admin_utils.DEFAULT_ADMIN_USER_IDS
    if len(ids) != 1:
        raise HTTPException(503, "Private inbox unavailable.", headers=PRIVATE)
    return next(iter(ids))


def _require(uid: int) -> None:
    if not designated(uid):
        raise HTTPException(403, "Private inbox.", headers=PRIVATE)


def _identity(uid: int) -> str:
    return f"label-drafts:{uid}"


def _archive_identity(uid: int) -> str:
    return f"label-drafts-archive:{uid}"


async def _lock(db: AsyncSession, uid: int) -> None:
    row = (
        await db.execute(
            select(User.id, User.email, User.access_level)
            .where(User.id == uid, User.deletion_retry_at.is_(None))
            .with_for_update()
        )
    ).one_or_none()
    if row is None or admin_utils.effective_access_level(row) != "owner":
        raise HTTPException(403, "Private inbox.", headers=PRIVATE)


async def _load(db: AsyncSession, uid: int) -> tuple[dict, int | None]:
    _require(uid)
    identity = _identity(uid)
    result = await inbox.read_snapshot(
        db, identity, expected_version=VERSION, max_age_s=float("inf")
    )
    if result.missing:
        return {}, None
    env = result.envelope
    if (
        not result.ok
        or env is None
        or env.identity != identity
        or not isinstance(env.payload, dict)
    ):
        raise HTTPException(503, "Private inbox unavailable.", headers=PRIVATE)
    return env.payload, result.generation


async def _load_archive(db: AsyncSession, uid: int) -> tuple[dict[str, dict], int | None]:
    _require(uid)
    identity = _archive_identity(uid)
    result = await inbox.read_snapshot(
        db, identity, expected_version=ARCHIVE_VERSION, max_age_s=float("inf")
    )
    if result.missing:
        return {}, None
    env = result.envelope
    if (
        not result.ok
        or env is None
        or env.identity != identity
        or not isinstance(env.payload, dict)
        or not isinstance(env.payload.get("archived"), dict)
    ):
        raise HTTPException(503, "Private inbox unavailable.", headers=PRIVATE)
    return env.payload["archived"], result.generation


def _spec(batch: str, items: list[dict]) -> dict:
    spec = game.build_game_cards_triage_spec(items)
    sources = {(it.get("card") or {}).get("source") or "guess" for it in items}
    if sources == {"discover"}:
        title = "Discover drafts"
        short_label = "Discover drafts"
        intro = (
            "Would you want to see this card in Discover? You may see the same market more than once. "
            "Grade each version on its own."
        )
    elif "discover" in sources:
        title = "Card drafts"
        short_label = "Card drafts"
        intro = (
            "Would you want to see or play this card? You may see the same market more than once. "
            "Grade each version on its own."
        )
    else:
        title = "Daily drafts"
        short_label = "Daily drafts"
        intro = (
            "Would you want to play this card? You may see the same market more than once. "
            "Grade each version on its own."
        )
    spec.update(
        batch_id=batch,
        # The unit here is the draft. Two treatments of the same subject
        # must both be graded, in the order supplied by the writer.
        allow_market_repeats=True,
        examples=[],
        # The pre-card guide already prints the five choice hints.
        instructions=[],
        title=title,
        short_label=short_label,
        intro=intro,
        used_for="Your grades guide the next drafts. Grading a card never schedules it.",
    )
    return spec


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key")
    return result


async def _read_import(request: Request) -> tuple[str, list[dict]]:
    # Authenticate before reading. Never echo validation inputs, even on 422.
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > MAX_BYTES:
            raise HTTPException(413, "Batch too large.", headers=PRIVATE)
        raw.extend(part)
    try:
        batch = Batch.model_validate(json.loads(raw, object_pairs_hook=_unique))
        items = []
        for row in batch.drafts:
            args = row.card.model_dump()
            explicit_layout = args.pop("layout", None)
            explicit_source = args.pop("source", None)
            if len({line.label for line in row.card.preview_rows}) != len(
                row.card.preview_rows
            ):
                raise ValueError
            if game.is_placeholder_card_text(row.card.prompt_text):
                raise ValueError
            item = game._game_card_triage_item(
                item_key=row.draft_id,
                source=explicit_source or "guess",
                **args,
            )
            if explicit_layout is not None:
                item["card"]["layout"] = explicit_layout
            if explicit_source == "discover":
                item["prompt"] = "Great, keep, fix, dull, or drop this card?"
                item["card"]["what_to_check"] = [
                    "Would you want to see this card in Discover? Is it clear on one read?"
                ]
            items.append(item)
        if len(set(d.draft_id for d in batch.drafts)) != len(items):
            raise ValueError
        mixed = labels.get_mixed_batch_items(
            batch.batch_id, spec_override=_spec(batch.batch_id, items)
        )
        if [it["item_key"] for it in mixed] != [it["item_key"] for it in items]:
            raise ValueError
        # Refuse unpaired surrogates and NUL before PostgreSQL JSON encoding.
        if b"\\u0000" in json.dumps(items, ensure_ascii=False).encode():
            raise ValueError
    except (ValueError, RecursionError):
        raise HTTPException(422, "Invalid draft batch.", headers=PRIVATE) from None
    return batch.batch_id, items


async def import_batch(db: AsyncSession, request: Request) -> dict:
    batch, items = await _read_import(request)
    uid = _owner()
    await _lock(db, uid)
    batches, version = await _load(db, uid)
    receipt = {"batch_id": batch, "count": len(items)}
    if batch in batches:
        if batches[batch] == items:
            return receipt
        raise HTTPException(409, "Batch already imported.", headers=PRIVATE)
    prior = {item["item_key"] for group in batches.values() for item in group}
    if any(item["item_key"] in prior for item in items):
        raise HTTPException(409, "Draft already imported.", headers=PRIVATE)
    now = inbox.utc_now()
    env = DurableEnvelope.build(
        identity=_identity(uid),
        schema_version=VERSION,
        source="labeling",
        generation=max((version or 0) + 1, generation_for(now)),
        generated_at=now,
        payload={**batches, batch: items},
    )
    saved = await inbox.publish_cas_snapshot_in_txn(
        db, env, expected_generation=version
    )
    if saved["status"] != "ok":
        raise HTTPException(
            409 if saved["status"] == "cas-miss" else 503,
            "Import not saved.",
            headers=PRIVATE,
        )
    await inbox.commit_answer(db)
    return receipt


async def _grades(db: AsyncSession, uid: int, batches: dict) -> dict[str, dict]:
    if not batches:
        return {}
    stmt = (
        select(
            RankingGrade.slate_id,
            RankingGrade.item_key,
            RankingGrade.grade,
            RankingGrade.graded_at,
            RankingGrade.note,
        )
        .where(
            RankingGrade.surface == SURFACE,
            RankingGrade.expert.is_(True),
            RankingGrade.grader == f"user:{uid}",
            RankingGrade.slate_id.in_(list(batches)),
        )
        .order_by(RankingGrade.id)
    )
    out = {batch: {} for batch in batches}
    for batch, key, code, stamp, note in (await db.execute(stmt)).all():
        out[batch][key] = {
            "item_key": key,
            "grade": labels.decode_label_grade(game.GAME_CARDS_SURFACE, code),
            "graded_at": stamp.isoformat(),
            "grader": f"user:{uid}",
            "expert": True,
            "note": note,
        }
    return out


def _is_plain_singles_batch(items: list[dict]) -> bool:
    """Plain singles carry no preview_rows; multi-option group cards stay web-only."""
    return bool(items) and all(
        not ((it.get("card") or {}).get("preview_rows"))
        for it in items
    )


async def listing(
    db: AsyncSession,
    uid: int,
    completed: dict,
    *,
    plain_singles_only: bool = False,
) -> list[dict]:
    if not designated(uid):
        return []
    batches, _ = await _load(db, uid)
    archived, _ = await _load_archive(db, uid)
    grades = await _grades(db, uid, batches)
    specs = []
    for batch in sorted(batches):
        if batch in archived:
            continue
        items = batches[batch]
        if plain_singles_only and not _is_plain_singles_batch(items):
            continue
        spec = _spec(batch, items)
        if len(batches) > 1:
            spec["title"] += " · " + batch.removeprefix(PREFIX)
        completed[game.GAME_CARDS_SURFACE, batch] = set(grades[batch])
        specs.append(spec)
    return specs


async def _any_saved_grade_count(db: AsyncSession, batch: str) -> int:
    rows = (
        await db.execute(
            select(RankingGrade.id).where(
                RankingGrade.surface == SURFACE,
                RankingGrade.slate_id == batch,
            )
        )
    ).all()
    return len(rows)


async def _distinct_answered_item_count(db: AsyncSession, batch: str) -> int:
    rows = (
        await db.execute(
            select(RankingGrade.item_key)
            .where(
                RankingGrade.surface == SURFACE,
                RankingGrade.slate_id == batch,
            )
            .distinct()
        )
    ).all()
    return len(rows)


async def archive_batch(
    db: AsyncSession,
    uid: int,
    batch: str,
    *,
    force: bool = False,
) -> dict:
    """Owner-only archive for a superseded unanswered 0/50 (or explicit force=true partial) draft batch."""
    _require(uid)
    await _lock(db, uid)
    batches, _ = await _load(db, uid)
    if not batch.startswith(PREFIX) or batch not in batches:
        raise HTTPException(404, "No such batch.", headers=PRIVATE)
    items = batches[batch]
    archived, version = await _load_archive(db, uid)
    saved_count = await _any_saved_grade_count(db, batch)
    if batch in archived:
        resp = {
            "batch_id": batch,
            "archived": True,
            "already_archived": True,
            "count": len(items),
            "saved_answers": saved_count,
        }
        if archived[batch].get("forced"):
            resp["forced"] = True
        return resp
    if len(items) != ARCHIVE_BATCH_SIZE:
        raise HTTPException(
            409,
            "Only unanswered 50-card draft batches can be archived.",
            headers=PRIVATE,
        )
    is_forced = False
    if saved_count > 0:
        if not force:
            raise HTTPException(
                409,
                "Cannot archive a batch with saved answers.",
                headers=PRIVATE,
            )
        distinct_answered = await _distinct_answered_item_count(db, batch)
        if distinct_answered >= len(items):
            raise HTTPException(
                409,
                "Cannot archive a completed batch.",
                headers=PRIVATE,
            )
        is_forced = True
    now = inbox.utc_now()
    entry: dict[str, Any] = {
        "archived_at": now.isoformat(),
        "archived_by": f"user:{uid}",
    }
    if is_forced:
        entry["forced"] = True
        entry["saved_answers_at_archive"] = saved_count
    env = DurableEnvelope.build(
        identity=_archive_identity(uid),
        schema_version=ARCHIVE_VERSION,
        source="labeling",
        generation=max((version or 0) + 1, generation_for(now)),
        generated_at=now,
        payload={"archived": {**archived, batch: entry}},
    )
    saved = await inbox.publish_cas_snapshot_in_txn(
        db, env, expected_generation=version
    )
    if saved["status"] != "ok":
        raise HTTPException(
            409 if saved["status"] == "cas-miss" else 503,
            "Archive not saved.",
            headers=PRIVATE,
        )
    await inbox.commit_answer(db)
    resp = {
        "batch_id": batch,
        "archived": True,
        "count": len(items),
        "saved_answers": saved_count,
    }
    if is_forced:
        resp["forced"] = True
    return resp


async def _batch(db: AsyncSession, uid: int, batch: str):
    batches, _ = await _load(db, uid)
    if batch not in batches:
        raise HTTPException(404, "No such batch.", headers=PRIVATE)
    return (
        _spec(batch, batches[batch]),
        (await _grades(db, uid, {batch: batches[batch]}))[batch],
    )


async def detail(
    db: AsyncSession,
    uid: int,
    batch: str,
    *,
    include_completed: bool = False,
    summary: bool = False,
):
    spec, grades = await _batch(db, uid, batch)
    archived, _ = await _load_archive(db, uid)
    if summary:
        payload = labels.summarize_batch_rows(
            batch,
            list(grades.values()),
            grader=f"user:{uid}",
            include_all_labelers=False,
            spec_override=spec,
        )
    else:
        payload = labels.build_batch_payload(
            batch,
            completed_keys=set(grades),
            include_completed=include_completed,
            spec_override=spec,
        )
    if batch in archived:
        payload["archived"] = True
    return payload


async def submit(db: AsyncSession, uid: int, body: Any) -> dict:
    _require(uid)
    if any(
        x is not None
        for x in (body.comparison_omit, body.played_reason, body.preview_receipt)
    ):
        raise HTTPException(422, "Unexpected answer fields.", headers=PRIVATE)
    code = labels.encode_label_grade(game.GAME_CARDS_SURFACE, body.answer)
    if code is None or body.answer not in {c["value"] for c in game.GAME_CARDS_CHOICES}:
        raise HTTPException(422, "Choose a card grade.", headers=PRIVATE)
    await _lock(db, uid)
    archived, _ = await _load_archive(db, uid)
    if body.batch_id in archived:
        raise HTTPException(409, "Batch archived.", headers=PRIVATE)
    spec, grades = await _batch(db, uid, body.batch_id)
    items = labels.get_mixed_batch_items(body.batch_id, spec_override=spec)
    if (
        body.position > len(items)
        or items[body.position - 1]["item_key"] != body.item_key
    ):
        raise HTTPException(422, "Draft and position must match.", headers=PRIVATE)
    note = (body.note or "").strip() or None
    prior = grades.get(body.item_key)
    if prior is not None:
        if (prior["grade"], prior["note"]) != (body.answer, note):
            if not body.revise:
                raise HTTPException(409, "Draft already graded.", headers=PRIVATE)
            existing_rows = (
                await db.execute(
                    select(RankingGrade)
                    .where(
                        RankingGrade.surface == SURFACE,
                        RankingGrade.slate_id == body.batch_id,
                        RankingGrade.grader == f"user:{uid}",
                        RankingGrade.expert.is_(True),
                        RankingGrade.item_key == body.item_key,
                    )
                    .order_by(RankingGrade.graded_at.desc(), RankingGrade.id.desc())
                )
            ).scalars().all()
            if not existing_rows:
                raise HTTPException(409, "Draft already graded.", headers=PRIVATE)
            for row in existing_rows:
                row.grade = code
                row.note = note
            await inbox.commit_answer(db)
    elif body.revise:
        raise HTTPException(409, "No previous grade to revise.", headers=PRIVATE)
    else:
        db.add(
            build_ranking_grade(
                slate_id=body.batch_id,
                surface=SURFACE,
                grader=f"user:{uid}",
                expert=True,
                position=body.position,
                item_key=body.item_key,
                grade=code,
                note=note,
                served_card=items[body.position - 1],
            )
        )
        await inbox.commit_answer(db)
    return dict(
        status="ok",
        batch_id=body.batch_id,
        surface=game.GAME_CARDS_SURFACE,
        item_key=body.item_key,
        position=body.position,
        answer=body.answer,
        grader=f"user:{uid}",
        expert=True,
    )


async def export(db: AsyncSession, request: Request, batch: str) -> dict:
    if admin_utils.account_access_level(request) is not None:
        uid, _ = admin_utils.require_owner_account(request)
        _require(uid)
    else:
        if not admin_utils._tokens_match(
            admin_utils.bearer_credentials(request), admin_utils._valid_readonly_token()
        ):
            raise HTTPException(403, "Private export.", headers=PRIVATE)
        uid = _owner()
    spec, grades = await _batch(db, uid, batch)
    rows = [
        dict(set=batch, item_key=key, draft_id=key, answer=grades[key]["grade"])
        for item in spec["real_items"]
        if (key := item["item_key"]) in grades
    ]
    return {"batch_id": batch, "count": len(rows), "rows": rows}
