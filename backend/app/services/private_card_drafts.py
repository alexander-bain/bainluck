"""Private pre-publication grading (857 A). No game readers or schedule writes."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Literal, Mapping

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, User
from app.routes import admin_utils
from app.services import cu_label_inbox as inbox
from app.utils import game_cards_label_batch as game
from app.utils import unified_labeling as labels
from app.utils.derived_cu_review import BATCH_PREFIX as DERIVED_CU_PREFIX
from app.utils.durable_state import DurableEnvelope, checksum_payload, generation_for
from app.utils.label_inbox_order import DRAFTS as PREFIX
from app.utils.ranking_grade_card import build_ranking_grade

logger = logging.getLogger(__name__)

SURFACE = "label_private_draft"
ARENA_SURFACE = "taste_arena_duel"
VERSION = "private-drafts/v1"
ARCHIVE_VERSION = "private-drafts-archive/v1"
SEALED_MANIFEST_VERSION = "private-drafts-sealed-manifest/v1"
FIRST_SHOWN_VERSION = "private-drafts-first-shown/v1"
ARCHIVE_BATCH_SIZE = 50
PRIVATE = {"Cache-Control": "private, no-store"}
MAX_BYTES = 1024 * 1024
_FIRST_SHOWN_MAX_CAS_RETRIES = 3
_BATCH_ID_RE = re.compile(r"^label-drafts-[a-z0-9][a-z0-9_-]{0,49}$")


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Line(_Input):
    label: str = Field(min_length=1, max_length=240)
    percent: int | None = Field(None, ge=0, le=100)
    display_value: str | None = Field(None, min_length=1, max_length=18)

    @model_validator(mode="after")
    def one_value(self):
        # An open market can round to 100 without being over (#12288). Its row says so in
        # words, and keeps the number that ranks it and fills its bar.
        nearly_certain = (self.percent, self.display_value) == (100, ">99%")
        if None not in (self.percent, self.display_value) and not nearly_certain:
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


class SealedManifestItem(_Input):
    item_key: str = Field(min_length=1, max_length=120)
    arm: str = Field(min_length=1, max_length=80)
    generator_family: str = Field(min_length=1, max_length=80)
    atom_ids: list[str] = Field(default_factory=list, max_length=64)
    story_cluster_ids: list[str] = Field(default_factory=list, max_length=64)
    frozen_scores: dict[str, Any] = Field(default_factory=dict)


class SealManifestRequest(_Input):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)
    snapshot_id: str = Field(min_length=1, max_length=120)
    manifest_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    is_historical_backfill: bool = False
    frozen_at: str | None = Field(None, max_length=64)
    items: dict[str, SealedManifestItem] = Field(min_length=1, max_length=500)


class Batch(_Input):
    model_config = ConfigDict(str_strip_whitespace=False)
    batch_id: str = Field(pattern=r"^label-drafts-[a-z0-9][a-z0-9_-]{0,49}$")
    drafts: list[Draft] = Field(min_length=1, max_length=500)
    # #16355: a research set brings its seal with it, so no card can be shown first.
    research: bool = False
    sealed_manifest: SealManifestRequest | None = None

    @model_validator(mode="after")
    def live_seal_only(self):
        # A historical upload says nothing about what was known before the first
        # look. It keeps its own route.
        if self.sealed_manifest is not None and self.sealed_manifest.is_historical_backfill:
            raise ValueError("An import carries a live seal only.")
        return self


def anonymized_grader_hash(grader: str | None) -> str:
    """Deterministic non-PII ``grader:<12-hex-sha256>`` identifier."""
    raw = str(grader or "").strip().lower()
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"grader:{digest}"


def parse_utc_datetime(value: datetime | str | None) -> datetime | None:
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc)
            if value.tzinfo is not None
            else value.replace(tzinfo=timezone.utc)
        )
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (
        parsed.astimezone(timezone.utc)
        if parsed.tzinfo is not None
        else parsed.replace(tzinfo=timezone.utc)
    )


def to_utc_iso(value: datetime | str | None) -> str | None:
    parsed = parse_utc_datetime(value)
    return parsed.isoformat() if parsed is not None else None


def is_provenance_verified(
    *,
    is_historical_backfill: bool,
    frozen_at: datetime | str | None,
    first_shown_at: datetime | str | None,
    first_answered_at: datetime | str | None,
) -> bool:
    """Return True only for live manifests with ``frozen_at < first_shown_at <= first_answered_at``."""
    if type(is_historical_backfill) is not bool or is_historical_backfill is not False:
        return False
    f_dt = parse_utc_datetime(frozen_at)
    s_dt = parse_utc_datetime(first_shown_at)
    a_dt = parse_utc_datetime(first_answered_at)
    if f_dt is None or s_dt is None or a_dt is None:
        return False
    return f_dt < s_dt <= a_dt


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


def _sealed_manifest_identity(uid: int, batch_id: str) -> str:
    return f"label-drafts-sealed:{uid}:{batch_id}"


def _first_shown_identity(uid: int, batch_id: str) -> str:
    return f"label-drafts-first-shown:{uid}:{batch_id}"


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


async def _load_sealed_manifest(
    db: AsyncSession, uid: int, batch_id: str
) -> dict[str, Any] | None:
    identity = _sealed_manifest_identity(uid, batch_id)
    result = await inbox.read_snapshot(
        db, identity, expected_version=SEALED_MANIFEST_VERSION, max_age_s=float("inf")
    )
    if result.missing:
        return None
    env = result.envelope
    if (
        not result.ok
        or env is None
        or env.identity != identity
        or not isinstance(env.payload, dict)
    ):
        raise HTTPException(503, "Sealed manifest unavailable.", headers=PRIVATE)
    return env.payload


async def _load_first_shown(
    db: AsyncSession, uid: int, batch_id: str
) -> tuple[dict[str, Any], int | None]:
    """The set's first-shown record, or an empty untracked one, and its generation.

    ``arena_timed`` lists the cards whose first Taste Arena deal this record
    covers. ``arena_tracked_from_import`` says that every deal was covered.
    """
    identity = _first_shown_identity(uid, batch_id)
    result = await inbox.read_snapshot(
        db, identity, expected_version=FIRST_SHOWN_VERSION, max_age_s=float("inf")
    )
    payload: Any = {"items": {}}
    if not result.missing:
        env = result.envelope
        if (
            not result.ok
            or env is None
            or env.identity != identity
            or not isinstance(env.payload, dict)
            or not isinstance(env.payload.get("items"), dict)
        ):
            raise HTTPException(503, "First-shown state unavailable.", headers=PRIVATE)
        payload = env.payload
    record = {
        "items": dict(payload["items"]),
        "tracked_from_import": payload.get("tracked_from_import") is True,
        "arena_tracked_from_import": payload.get("arena_tracked_from_import") is True,
        "arena_timed": [str(k) for k in payload.get("arena_timed") or []],
    }
    return record, None if result.missing else result.generation


async def _record_first_shown(
    db: AsyncSession,
    uid: int,
    batch_id: str,
    item_keys: list[str],
    *,
    in_arena: bool = False,
) -> None:
    """Write-once server UTC stamp for each item the first time it is served to the grader.

    Skips pre-upgrade batches that lack ``tracked_from_import: True`` so prior
    untracked views can never be mislabeled as post-upgrade first views. For
    tracked batches, fails closed with HTTP 503 if first-shown state cannot be
    read or persisted. ``in_arena`` also notes that a Taste Arena deal of these
    items is covered by the record (#16355).
    """
    ordered_keys = [k for k in dict.fromkeys(item_keys) if k]
    if not ordered_keys:
        return
    identity = _first_shown_identity(uid, batch_id)
    for _ in range(_FIRST_SHOWN_MAX_CAS_RETRIES):
        record, gen = await _load_first_shown(db, uid, batch_id)
        if not record["tracked_from_import"]:
            return
        missing = [k for k in ordered_keys if k not in record["items"]]
        newly_timed = [
            k for k in ordered_keys if in_arena and k not in record["arena_timed"]
        ]
        if not missing and not newly_timed:
            return
        now = inbox.utc_now()
        stamp = to_utc_iso(now)
        env = DurableEnvelope.build(
            identity=identity,
            schema_version=FIRST_SHOWN_VERSION,
            source="labeling",
            generation=max((gen or 0) + 1, generation_for(now)),
            generated_at=now,
            payload={
                "batch_id": batch_id,
                **record,
                "items": {**record["items"], **{k: stamp for k in missing}},
                "arena_timed": [*record["arena_timed"], *newly_timed],
            },
        )
        saved = await inbox.publish_cas_snapshot_in_txn(
            db, env, expected_generation=gen
        )
        if saved["status"] == "ok":
            await inbox.commit_answer(db)
            return
        if saved["status"] != "cas-miss":
            logger.warning("First-shown CAS write failed.")
            raise HTTPException(503, "First-shown state unavailable.", headers=PRIVATE)
    logger.warning("First-shown CAS retries exhausted.")
    raise HTTPException(503, "First-shown state unavailable.", headers=PRIVATE)


async def _arena_history(
    db: AsyncSession, uid: int, batch: str
) -> tuple[set[str], bool]:
    """This set's cards the grader's Arena ever dealt, and whether that list is whole."""
    from app.services import taste_arena_service as arena

    identity = arena.profile_identity(uid)
    result = await inbox.read_snapshot(
        db,
        identity,
        expected_version=arena.PROFILE_SCHEMA_VERSION,
        max_age_s=float("inf"),
    )
    if result.missing:
        return set(), True
    env = result.envelope
    if not result.ok or env is None or not isinstance(env.payload, dict):
        raise HTTPException(503, "First-shown state unavailable.", headers=PRIVATE)
    return arena.dealt_draft_keys(env.payload, batch)


async def seal_manifest(
    db: AsyncSession, batch_id: str, body: SealManifestRequest
) -> dict[str, Any]:
    """Write-once sealed pre-offer manifest stored in ``durable_state_snapshots``."""
    if not _BATCH_ID_RE.match(batch_id):
        raise HTTPException(422, "Invalid batch_id.", headers=PRIVATE)
    uid = _owner()
    await _lock(db, uid)
    receipt = await _seal_in_txn(db, uid, batch_id, body)
    if not receipt["already_sealed"]:
        await inbox.commit_answer(db)
    return receipt


async def _seal_in_txn(
    db: AsyncSession,
    uid: int,
    batch_id: str,
    body: SealManifestRequest,
    *,
    importing: list[dict] | None = None,
) -> dict[str, Any]:
    """Check and write one seal in the caller's open transaction. Never commits.

    ``importing`` is the set an import is about to save, so its cards and their
    seal are committed together or not at all (#16355).
    """
    items_map: dict[str, dict[str, Any]] = {
        draft_id: item.model_dump() for draft_id, item in body.items.items()
    }
    for draft_id, sealed_item in items_map.items():
        if sealed_item.get("item_key") != draft_id:
            raise HTTPException(
                422,
                "Sealed manifest item_key must match its draft_id key.",
                headers=PRIVATE,
            )

    if body.is_historical_backfill:
        hist_frozen = to_utc_iso(body.frozen_at)
        if hist_frozen is None:
            raise HTTPException(
                422,
                "Historical backfill requires a valid ISO-8601 frozen_at timestamp.",
                headers=PRIVATE,
            )
        canonical_body: dict[str, Any] = {
            "batch_id": batch_id,
            "snapshot_id": body.snapshot_id,
            "is_historical_backfill": True,
            "frozen_at": hist_frozen,
            "items": items_map,
        }
        frozen_at_iso = hist_frozen
    else:
        if body.frozen_at is not None:
            raise HTTPException(
                422,
                "Live manifests cannot supply frozen_at; server stamps UTC time.",
                headers=PRIVATE,
            )
        canonical_body = {
            "batch_id": batch_id,
            "snapshot_id": body.snapshot_id,
            "is_historical_backfill": False,
            "items": items_map,
        }
        frozen_at_iso = to_utc_iso(inbox.utc_now())

    expected_sha256 = checksum_payload(canonical_body)
    if body.manifest_sha256 is not None and body.manifest_sha256 != expected_sha256:
        raise HTTPException(
            422,
            "Supplied manifest_sha256 does not match payload digest.",
            headers=PRIVATE,
        )
    manifest_sha256 = expected_sha256

    if not body.is_historical_backfill:
        batch_items = importing
        if batch_items is None:
            batch_items = (await _load(db, uid))[0].get(batch_id)
        if batch_items is not None:
            spec = _spec(batch_id, batch_items)
            batch_keys = {str(d["item_key"]) for d in spec["real_items"]}
            if set(items_map.keys()) != batch_keys:
                raise HTTPException(
                    422,
                    "Live sealed manifest must cover every draft in the batch.",
                    headers=PRIVATE,
                )

    existing = await _load_sealed_manifest(db, uid, batch_id)
    if existing is not None:
        same_digest = existing.get("manifest_sha256") == manifest_sha256
        same_snapshot = existing.get("snapshot_id") == body.snapshot_id
        same_hist = existing.get("is_historical_backfill") is body.is_historical_backfill
        same_items = existing.get("items") == items_map
        same_frozen = (
            (not body.is_historical_backfill)
            or (existing.get("frozen_at") == frozen_at_iso)
        )
        if same_digest and same_snapshot and same_hist and same_items and same_frozen:
            return {
                "batch_id": batch_id,
                "snapshot_id": existing["snapshot_id"],
                "manifest_sha256": existing["manifest_sha256"],
                "frozen_at": existing["frozen_at"],
                "is_historical_backfill": existing["is_historical_backfill"],
                "item_count": len(existing.get("items") or {}),
                "already_sealed": True,
            }
        raise HTTPException(
            409,
            "Sealed manifest already exists with a different digest.",
            headers=PRIVATE,
        )

    if not body.is_historical_backfill:
        answered = await _any_saved_grade_count(db, batch_id) > 0
        if answered or await _arena_answers(db, batch_id):
            raise HTTPException(
                409,
                "Cannot seal a live manifest after answers exist.",
                headers=PRIVATE,
            )

    now = inbox.utc_now()
    if frozen_at_iso is None:
        frozen_at_iso = to_utc_iso(now)
    manifest_payload: dict[str, Any] = {
        "batch_id": batch_id,
        "snapshot_id": body.snapshot_id,
        "manifest_sha256": manifest_sha256,
        "frozen_at": frozen_at_iso,
        "is_historical_backfill": bool(body.is_historical_backfill),
        "items": items_map,
    }
    env = DurableEnvelope.build(
        identity=_sealed_manifest_identity(uid, batch_id),
        schema_version=SEALED_MANIFEST_VERSION,
        source="labeling",
        generation=generation_for(now),
        generated_at=now,
        payload=manifest_payload,
    )
    saved = await inbox.publish_cas_snapshot_in_txn(
        db, env, expected_generation=None
    )
    if saved["status"] != "ok":
        raise HTTPException(
            409 if saved["status"] == "cas-miss" else 503,
            "Sealed manifest already exists." if saved["status"] == "cas-miss" else "Sealed manifest not saved.",
            headers=PRIVATE,
        )
    return {
        "batch_id": batch_id,
        "snapshot_id": body.snapshot_id,
        "manifest_sha256": manifest_sha256,
        "frozen_at": frozen_at_iso,
        "is_historical_backfill": bool(body.is_historical_backfill),
        "item_count": len(items_map),
        "already_sealed": False,
    }


def _spec(batch: str, items: list[dict]) -> dict:
    spec = game.build_game_cards_triage_spec(items)
    sources = {(it.get("card") or {}).get("source") or "guess" for it in items}
    if batch.startswith(DERIVED_CU_PREFIX) and sources == {"guess"}:
        title = short_label = "Rodeo and duel drafts"
        intro = "Would you play this card? Grade each one on its own. Grading never publishes it."
    elif sources == {"discover"}:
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


async def _read_import(request: Request) -> tuple[Batch, list[dict]]:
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
    return batch, items


def _require_live_seal(manifest: Mapping[str, Any] | None) -> None:
    if manifest is None or manifest.get("is_historical_backfill") is not False:
        raise HTTPException(
            422, "A research set must be sealed when it is imported.", headers=PRIVATE
        )


def _seal_receipt(seal: dict[str, Any]) -> dict[str, Any]:
    return {k: seal[k] for k in ("manifest_sha256", "frozen_at", "item_count", "already_sealed")}


async def import_batch(db: AsyncSession, request: Request) -> dict:
    """Save one draft set and, when it brings one, its seal, in one transaction."""
    body, items = await _read_import(request)
    batch = body.batch_id
    uid = _owner()
    await _lock(db, uid)
    batches, version = await _load(db, uid)
    receipt: dict[str, Any] = {"batch_id": batch, "count": len(items)}
    if batch in batches:
        if batches[batch] != items:
            raise HTTPException(409, "Batch already imported.", headers=PRIVATE)
        if body.sealed_manifest is not None:
            seal = await _seal_in_txn(db, uid, batch, body.sealed_manifest, importing=items)
            if not seal["already_sealed"]:
                await inbox.commit_answer(db)
            receipt["sealed_manifest"] = _seal_receipt(seal)
        elif body.research:
            _require_live_seal(await _load_sealed_manifest(db, uid, batch))
        return receipt
    prior = {item["item_key"] for group in batches.values() for item in group}
    if any(item["item_key"] in prior for item in items):
        raise HTTPException(409, "Draft already imported.", headers=PRIVATE)
    if body.sealed_manifest is not None:
        seal = await _seal_in_txn(db, uid, batch, body.sealed_manifest, importing=items)
        receipt["sealed_manifest"] = _seal_receipt(seal)
        existing_manifest = None
    else:
        existing_manifest = await _load_sealed_manifest(db, uid, batch)
        if body.research:
            _require_live_seal(existing_manifest)
    if (
        existing_manifest is not None
        and existing_manifest.get("is_historical_backfill") is False
    ):
        sealed_keys = set((existing_manifest.get("items") or {}).keys())
        imported_keys = {str(item["item_key"]) for item in items}
        if sealed_keys != imported_keys:
            raise HTTPException(
                409,
                "Imported drafts do not match existing sealed manifest items.",
                headers=PRIVATE,
            )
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
    fs_env = DurableEnvelope.build(
        identity=_first_shown_identity(uid, batch),
        schema_version=FIRST_SHOWN_VERSION,
        source="labeling",
        generation=generation_for(now),
        generated_at=now,
        payload={
            "batch_id": batch,
            "tracked_from_import": True,
            "arena_tracked_from_import": True,
            "items": {},
        },
    )
    fs_saved = await inbox.publish_cas_snapshot_in_txn(
        db, fs_env, expected_generation=None
    )
    if fs_saved["status"] != "ok":
        raise HTTPException(
            503,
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


async def _arena_answers(db: AsyncSession, batch: str) -> list[dict[str, Any]]:
    """Taste Arena turns that showed a draft of this batch, one entry per draft (#16355).

    ``graded_at`` moves when a turn is revised, so the first answer is the time
    the turn itself carries. A turn saved before it carried one has a known first
    answer only while it was never revised.
    """
    rows = (
        await db.execute(
            select(
                RankingGrade.slate_id,
                RankingGrade.graded_at,
                RankingGrade.served_card_json,
            )
            .where(RankingGrade.surface == ARENA_SURFACE)
            .order_by(RankingGrade.id)
        )
    ).all()
    out: list[dict[str, Any]] = []
    for duel_id, graded_at, served in rows:
        if not isinstance(served, Mapping):
            continue
        for side in ("a", "b"):
            key = str(served.get(f"draft_key_{side}") or "")
            if not key or str(served.get(f"draft_batch_{side}") or "") != batch:
                continue
            first = served.get("first_answered_at")
            if not first and not served.get("revised"):
                first = graded_at
            out.append(
                {
                    "duel_id": duel_id,
                    "item_key": key,
                    "side": side,
                    "verdict": served.get("verdict"),
                    "user_id": served.get("user_id"),
                    "first_answered_at": to_utc_iso(first),
                    "answered_at": to_utc_iso(graded_at),
                }
            )
    return out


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
        served_keys = [
            str(it["item_key"])
            for it in payload.get("items") or ()
            if isinstance(it, Mapping) and it.get("item_key")
        ]
        if served_keys:
            await _record_first_shown(db, uid, batch, served_keys)
    if batch in archived:
        payload["archived"] = True
    return payload


async def submit(db: AsyncSession, uid: int, body: Any) -> dict:
    _require(uid)
    if any(
        x is not None
        for x in (
            body.comparison_omit,
            body.comparison_labels,
            body.played_reason,
            body.preview_receipt,
        )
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


async def export(
    db: AsyncSession,
    request: Request,
    batch: str,
    *,
    include_sealed_manifest: bool = False,
) -> dict:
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
    shown, _ = await _load_first_shown(db, uid, batch)
    tracked_from_import = shown["tracked_from_import"]
    dealt_in_arena, history_whole = await _arena_history(db, uid, batch)
    manifest: dict[str, Any] | None = None
    if include_sealed_manifest:
        manifest = await _load_sealed_manifest(db, uid, batch)
    manifest_items: dict[str, Any] = {}
    if manifest is not None and isinstance(manifest.get("items"), Mapping):
        manifest_items = dict(manifest["items"])
    batch_item_keys = {str(it["item_key"]) for it in spec["real_items"]}

    def _first_shown(key: str) -> str | None:
        """The first look, or None when an earlier one may have gone unrecorded."""
        if not tracked_from_import:
            return None
        if key not in shown["arena_timed"] and (
            # The Arena dealt it before it kept this time (#16355), or may have.
            key in dealt_in_arena
            or not (history_whole or shown["arena_tracked_from_import"])
        ):
            return None
        return to_utc_iso(shown["items"].get(key))

    def _verified(key: str, first_answered_iso: str | None) -> bool:
        if manifest is None or not tracked_from_import:
            return False
        sealed_entry = manifest_items.get(key)
        return (
            isinstance(sealed_entry, Mapping)
            and sealed_entry.get("item_key") in (None, "", key)
            and is_provenance_verified(
                is_historical_backfill=bool(manifest.get("is_historical_backfill")),
                frozen_at=manifest.get("frozen_at"),
                first_shown_at=_first_shown(key),
                first_answered_at=first_answered_iso,
            )
        )

    rows: list[dict[str, Any]] = []
    for item in spec["real_items"]:
        key = item["item_key"]
        if key not in grades:
            continue
        grade_row = grades[key]
        first_answered_iso = to_utc_iso(grade_row.get("graded_at"))
        answered_iso = to_utc_iso(grade_row.get("answered_at")) or first_answered_iso
        entry: dict[str, Any] = {
            "set": batch,
            "item_key": key,
            "draft_id": key,
            "answer": grade_row["grade"],
            "answered_at": answered_iso,
            "first_answered_at": first_answered_iso,
            "first_shown_at": _first_shown(key),
            "grader_hash": anonymized_grader_hash(grade_row.get("grader")),
        }
        if include_sealed_manifest:
            entry["provenance_verified"] = _verified(key, first_answered_iso)
        rows.append(entry)
    # #16355: the same drafts can be answered in pairs in the Taste Arena. Those
    # answers are a verdict on two cards, so they are listed beside the single
    # grades and never counted as one.
    arena_rows: list[dict[str, Any]] = []
    for turn in await _arena_answers(db, batch):
        key = turn["item_key"]
        if key not in batch_item_keys or str(turn.pop("user_id")) != str(uid):
            continue
        arena_entry: dict[str, Any] = {
            "set": batch,
            "draft_id": key,
            **turn,
            "first_shown_at": _first_shown(key),
            "grader_hash": anonymized_grader_hash(f"user:{uid}"),
        }
        if include_sealed_manifest:
            arena_entry["provenance_verified"] = _verified(key, turn["first_answered_at"])
        arena_rows.append(arena_entry)
    out: dict[str, Any] = {
        "batch_id": batch,
        "count": len(rows),
        "rows": rows,
        "arena_count": len(arena_rows),
        "arena_rows": arena_rows,
    }
    if include_sealed_manifest:
        sealed_manifests: dict[str, Any] = {}
        if manifest is not None:
            every_draft_covered = bool(batch_item_keys) and batch_item_keys.issubset(
                manifest_items.keys()
            )
            answered = [*rows, *arena_rows]
            batch_verified = (
                tracked_from_import
                and bool(answered)
                and every_draft_covered
                and manifest.get("is_historical_backfill") is False
                and all(r.get("provenance_verified") is True for r in answered)
            )
            sealed_manifests[batch] = {
                "batch_id": batch,
                "snapshot_id": manifest.get("snapshot_id"),
                "manifest_sha256": manifest.get("manifest_sha256"),
                "frozen_at": manifest.get("frozen_at"),
                "is_historical_backfill": manifest.get("is_historical_backfill"),
                "items": manifest_items,
                "provenance_verified": batch_verified,
            }
        out["sealed_manifests"] = sealed_manifests
    return out
