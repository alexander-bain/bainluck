"""Write-once service layer for ``research_trial_manifests`` (#16355).

Guarantees:
1. Inserts use ``INSERT ... ON CONFLICT (trial_key) DO NOTHING RETURNING ...``
   so concurrent writers serialize cleanly on the unique index without ever
   overwriting an existing manifest.
2. Re-sealing an identical manifest (same digest, batch, snapshot, and
   provenance flag/timestamp) is idempotent (``already_sealed=True``); any
   difference raises ``ManifestConflictError`` (HTTP 409).
3. Unsealed reads (``list_unsealed_trial_manifests``, ``get_unsealed_trial_manifest``,
   ``export_trial_manifest(..., include_sealed=False)``) **never select** the
   ``sealed_payload`` column from PostgreSQL.
4. Sealed exports (``export_trial_manifest(..., include_sealed=True)``) recompute
   the SHA-256 digest over the stored row and fail closed with
   ``ManifestIntegrityError`` if a tampered row ever fails verification.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    DurableStateSnapshot,
    RankingGrade,
    ResearchTrialManifest,
)
from app.utils.trial_manifest_contract import (
    BENCHMARK_AUDIT_SCHEMA_VERSION,
    BENCHMARK_STATUSES,
    SCHEMA_VERSION,
    ManifestConflictError,
    ManifestIntegrityError,
    ManifestNotFoundError,
    anonymize_grader_id,
    classify_benchmark_item,
    format_utc_iso,
    parse_utc_datetime,
    project_sealed_manifest,
    project_unsealed_manifest,
    provenance_mode_for,
    validate_trial_manifest_input,
    verify_row_digest,
)

#: Explicitly projected unsealed columns — ``sealed_payload`` is intentionally
#: absent so unsealed queries cannot read or leak sealed ground truth.
_UNSEALED_COLUMNS = (
    ResearchTrialManifest.trial_key,
    ResearchTrialManifest.batch_id,
    ResearchTrialManifest.snapshot_id,
    ResearchTrialManifest.schema_version,
    ResearchTrialManifest.manifest_sha256,
    ResearchTrialManifest.item_count,
    ResearchTrialManifest.is_historical_backfill,
    ResearchTrialManifest.public_metadata,
    ResearchTrialManifest.frozen_at,
    ResearchTrialManifest.historical_frozen_at,
    ResearchTrialManifest.created_by,
)

_FULL_COLUMNS = (*_UNSEALED_COLUMNS, ResearchTrialManifest.sealed_payload)


def _row_to_dict(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return dict(mapping)


async def seal_trial_manifest(
    db: AsyncSession,
    *,
    trial_key: str,
    batch_id: str,
    snapshot_id: str,
    item_count: int,
    sealed_payload: Mapping[str, Any],
    public_metadata: Mapping[str, Any] | None = None,
    schema_version: str = SCHEMA_VERSION,
    is_historical_backfill: bool = False,
    historical_frozen_at: datetime | str | None = None,
    expected_sha256: str | None = None,
    created_by: str = "system",
    commit: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Atomically insert one write-once manifest.

    Returns ``(unsealed_projection, already_sealed)``. Never returns
    ``sealed_payload``. Raises ``ManifestDigestMismatchError`` on digest
    mismatch, ``ManifestValidationError`` on invalid input or forbidden keys in
    ``public_metadata``, and ``ManifestConflictError`` if ``trial_key`` already
    exists with different content.
    """
    validated = validate_trial_manifest_input(
        trial_key=trial_key,
        batch_id=batch_id,
        snapshot_id=snapshot_id,
        item_count=item_count,
        sealed_payload=sealed_payload,
        public_metadata=public_metadata,
        schema_version=schema_version,
        is_historical_backfill=is_historical_backfill,
        historical_frozen_at=historical_frozen_at,
        expected_sha256=expected_sha256,
        created_by=created_by,
    )

    stmt = (
        pg_insert(ResearchTrialManifest)
        .values(
            trial_key=validated.trial_key,
            batch_id=validated.batch_id,
            snapshot_id=validated.snapshot_id,
            schema_version=validated.schema_version,
            manifest_sha256=validated.manifest_sha256,
            item_count=validated.item_count,
            is_historical_backfill=validated.is_historical_backfill,
            public_metadata=validated.public_metadata,
            sealed_payload=validated.sealed_payload,
            historical_frozen_at=validated.historical_frozen_at,
            created_by=validated.created_by,
        )
        .on_conflict_do_nothing(
            index_elements=[ResearchTrialManifest.trial_key]
        )
        .returning(*_UNSEALED_COLUMNS)
    )
    inserted = (await db.execute(stmt)).mappings().one_or_none()
    if inserted is not None:
        if commit:
            await db.commit()
        return project_unsealed_manifest(_row_to_dict(inserted)), False

    existing = (
        await db.execute(
            select(*_UNSEALED_COLUMNS).where(
                ResearchTrialManifest.trial_key == validated.trial_key
            )
        )
    ).mappings().one_or_none()
    if existing is None:
        # Should not happen unless an external transaction rolled back mid-race.
        raise ManifestConflictError(
            f"Conflict sealing trial_key={validated.trial_key!r}; retry."
        )

    existing_dict = _row_to_dict(existing)
    same = (
        existing_dict["manifest_sha256"] == validated.manifest_sha256
        and existing_dict["batch_id"] == validated.batch_id
        and existing_dict["snapshot_id"] == validated.snapshot_id
        and existing_dict["schema_version"] == validated.schema_version
        and int(existing_dict["item_count"]) == validated.item_count
        and bool(existing_dict["is_historical_backfill"])
        is validated.is_historical_backfill
        and format_utc_iso(existing_dict.get("historical_frozen_at"))
        == validated.historical_frozen_at_iso
    )
    if same:
        return project_unsealed_manifest(existing_dict), True

    raise ManifestConflictError(
        f"Sealed manifest already exists for trial_key={validated.trial_key!r} "
        "with a different digest or metadata."
    )


async def list_unsealed_trial_manifests(
    db: AsyncSession,
    *,
    batch_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """List unsealed manifest metadata without selecting ``sealed_payload``."""
    bounded_limit = max(1, min(int(limit), 500))
    stmt = select(*_UNSEALED_COLUMNS)
    if batch_id is not None:
        stmt = stmt.where(ResearchTrialManifest.batch_id == batch_id)
    stmt = stmt.order_by(
        ResearchTrialManifest.frozen_at.desc(),
        ResearchTrialManifest.trial_key.asc(),
    ).limit(bounded_limit)
    rows = (await db.execute(stmt)).mappings().all()
    return [project_unsealed_manifest(_row_to_dict(r)) for r in rows]


async def get_unsealed_trial_manifest(
    db: AsyncSession, trial_key: str
) -> dict[str, Any]:
    """Read one unsealed manifest without selecting ``sealed_payload``."""
    row = (
        await db.execute(
            select(*_UNSEALED_COLUMNS).where(
                ResearchTrialManifest.trial_key == trial_key
            )
        )
    ).mappings().one_or_none()
    if row is None:
        raise ManifestNotFoundError(
            f"No trial manifest found for trial_key={trial_key!r}."
        )
    return project_unsealed_manifest(_row_to_dict(row))


async def export_trial_manifest(
    db: AsyncSession,
    trial_key: str,
    *,
    include_sealed: bool = False,
) -> dict[str, Any]:
    """Read-only export for ``/evals`` audits and cloud courier checks.

    When ``include_sealed`` is False (default), delegates to
    :func:`get_unsealed_trial_manifest` so PostgreSQL never reads
    ``sealed_payload``. When True, recomputes SHA-256 and raises
    :class:`ManifestIntegrityError` on any mismatch.
    """
    if not include_sealed:
        return await get_unsealed_trial_manifest(db, trial_key)

    row = (
        await db.execute(
            select(*_FULL_COLUMNS).where(
                ResearchTrialManifest.trial_key == trial_key
            )
        )
    ).mappings().one_or_none()
    if row is None:
        raise ManifestNotFoundError(
            f"No trial manifest found for trial_key={trial_key!r}."
        )
    row_dict = _row_to_dict(row)
    if not verify_row_digest(row_dict):
        raise ManifestIntegrityError(
            f"Stored manifest integrity check failed for trial_key={trial_key!r}."
        )
    return project_sealed_manifest(row_dict, digest_verified=True)


_CLASSIC_DRAFT_SURFACE = "label_private_draft"
_ARENA_DUEL_SURFACE = "taste_arena_duel"
_ARENA_OFFER_TIME_KEYS = ("shown_at", "dealt_at", "offered_at", "served_at", "created_at", "ts")


def _min_dt(current: datetime | None, candidate: datetime | None) -> datetime | None:
    if candidate is None:
        return current
    if current is None or candidate < current:
        return candidate
    return current


def _extract_arena_offer_times(
    profile: Mapping[str, Any], batch_id: str, manifest_keys: set[str]
) -> dict[str, datetime]:
    """Extract earliest timestamped Arena offer exposure per draft item key."""
    found: dict[str, datetime] = {}

    def _record_card(card: Any, fallback_dt: datetime | None) -> None:
        if not isinstance(card, Mapping):
            return
        bid = str(card.get("draft_batch_id") or "").strip()
        ik = str(card.get("draft_item_key") or "").strip()
        if bid != batch_id or ik not in manifest_keys:
            return
        card_dt = fallback_dt
        for tkey in _ARENA_OFFER_TIME_KEYS:
            parsed = parse_utc_datetime(card.get(tkey))
            if parsed is not None:
                card_dt = _min_dt(card_dt, parsed)
        if card_dt is not None:
            found[ik] = _min_dt(found.get(ik), card_dt) or card_dt

    def _record_offer(offer: Any) -> None:
        if not isinstance(offer, Mapping):
            return
        offer_dt: datetime | None = None
        for tkey in _ARENA_OFFER_TIME_KEYS:
            parsed = parse_utc_datetime(offer.get(tkey))
            if parsed is not None:
                offer_dt = _min_dt(offer_dt, parsed)
        for side_key in ("card_a", "card_b", "card_a_full", "card_b_full"):
            _record_card(offer.get(side_key), offer_dt)
        # Also support flat batch/key side fields if present on an offer record.
        for side in ("a", "b"):
            bid = str(offer.get(f"draft_batch_{side}") or "").strip()
            ik = str(offer.get(f"draft_key_{side}") or "").strip()
            if bid == batch_id and ik in manifest_keys and offer_dt is not None:
                found[ik] = _min_dt(found.get(ik), offer_dt) or offer_dt

    served = profile.get("served_duels")
    if isinstance(served, Mapping):
        for offer in served.values():
            _record_offer(offer)
    last_turn = profile.get("last_turn")
    if isinstance(last_turn, Mapping):
        _record_offer(last_turn)
    history = profile.get("history")
    if isinstance(history, list):
        for entry in history:
            _record_offer(entry)
    return found


async def audit_trial_manifest_benchmark(
    db: AsyncSession,
    trial_key: str,
    *,
    include_sealed_items: bool = False,
    allow_incomplete_sealed: bool = False,
) -> dict[str, Any]:
    """Join one sealed manifest against Classic/Arena grades and first-shown logs (#16355 Slice 3).

    Guarantees:
    - Verifies canonical SHA-256 digest of the stored manifest row before joining.
    - Separates historical backfills (``is_historical_backfill=True``) from live
      DB-stamped blind credit (always classified ``historical_backfill``).
    - Prevents the #16490 unanswered-Arena-offer-before-seal bug by checking
      both ``label-drafts-first-shown:%:{batch_id}`` and ``taste-arena-profile:%``
      dealt history / offer timestamps before checking ``pending_unanswered``.
    - Never emits raw grader emails, usernames, or user IDs (scoped SHA-256 hashes only).
    - Withholds per-item sealed forecasts by default, and refuses
      ``include_sealed_items=True`` on incomplete trials when
      ``allow_incomplete_sealed`` is False.
    """
    from app.services import taste_arena_service as arena_svc

    row = (
        await db.execute(
            select(*_FULL_COLUMNS).where(
                ResearchTrialManifest.trial_key == trial_key
            )
        )
    ).mappings().one_or_none()
    if row is None:
        raise ManifestNotFoundError(
            f"No trial manifest found for trial_key={trial_key!r}."
        )
    row_dict = _row_to_dict(row)
    if not verify_row_digest(row_dict):
        raise ManifestIntegrityError(
            f"Stored manifest integrity check failed for trial_key={trial_key!r}."
        )

    batch_id = str(row_dict["batch_id"])
    is_historical = bool(row_dict["is_historical_backfill"])
    sealed_raw = (
        row_dict.get("historical_frozen_at")
        if is_historical
        else row_dict.get("frozen_at")
    )
    sealed_dt = parse_utc_datetime(sealed_raw)
    if sealed_dt is None:
        raise ManifestIntegrityError(
            f"Stored manifest missing valid seal timestamp for trial_key={trial_key!r}."
        )
    sealed_iso = sealed_dt.isoformat()

    sealed_payload = row_dict.get("sealed_payload") or {}
    sealed_items_raw = (
        sealed_payload.get("items") if isinstance(sealed_payload, Mapping) else {}
    )
    if not isinstance(sealed_items_raw, Mapping) or not sealed_items_raw:
        raise ManifestIntegrityError(
            f"Stored manifest missing valid items mapping for trial_key={trial_key!r}."
        )
    manifest_keys = sorted(str(k) for k in sealed_items_raw.keys())
    manifest_key_set = set(manifest_keys)

    # Per-item and per-grader accumulators (never storing raw grader identifiers in output).
    earliest_shown: dict[str, datetime | None] = {k: None for k in manifest_keys}
    earliest_answered: dict[str, datetime | None] = {k: None for k in manifest_keys}
    shown_by_item_grader: dict[str, dict[str, datetime | None]] = {
        k: {} for k in manifest_keys
    }
    answered_by_item_grader: dict[str, dict[str, datetime | None]] = {
        k: {} for k in manifest_keys
    }
    missing_first_answer_graders: dict[str, set[str]] = {k: set() for k in manifest_keys}
    arena_timed_by_grader: dict[str, set[str]] = {}
    arena_dealt_by_grader: dict[str, set[str]] = {}
    arena_history_whole_by_grader: dict[str, bool] = {}
    classic_tracked_from_import_by_grader: dict[str, bool] = {}
    arena_tracked_from_import_by_grader: dict[str, bool] = {}
    classic_counts: dict[str, int] = {k: 0 for k in manifest_keys}
    arena_counts: dict[str, int] = {k: 0 for k in manifest_keys}
    grader_hashes: dict[str, set[str]] = {k: set() for k in manifest_keys}

    # 1. Classic grades (label_private_draft)
    classic_rows = (
        await db.execute(
            select(
                RankingGrade.item_key,
                RankingGrade.grader,
                RankingGrade.graded_at,
                RankingGrade.served_card_json,
            ).where(
                RankingGrade.surface == _CLASSIC_DRAFT_SURFACE,
                RankingGrade.slate_id == batch_id,
                RankingGrade.item_key.in_(manifest_keys),
            )
        )
    ).all()
    for ikey_raw, raw_grader, graded_at, served_card in classic_rows:
        ikey = str(ikey_raw)
        if ikey not in manifest_key_set:
            continue
        ans_dt: datetime | None = None
        if isinstance(served_card, Mapping):
            ans_dt = parse_utc_datetime(served_card.get("first_answered_at"))
        if ans_dt is None:
            ans_dt = parse_utc_datetime(graded_at)
        grader_id = str(raw_grader).strip() if raw_grader is not None else ""
        earliest_answered[ikey] = _min_dt(earliest_answered[ikey], ans_dt)
        if ans_dt is None:
            missing_first_answer_graders[ikey].add(grader_id)
            answered_by_item_grader[ikey].setdefault(grader_id, None)
        else:
            answered_by_item_grader[ikey][grader_id] = _min_dt(
                answered_by_item_grader[ikey].get(grader_id), ans_dt
            )
        classic_counts[ikey] += 1
        if grader_id:
            grader_hashes[ikey].add(anonymize_grader_id(trial_key, grader_id))

    # 2. Arena grades (taste_arena_duel)
    arena_rows = (
        await db.execute(
            select(
                RankingGrade.grader,
                RankingGrade.graded_at,
                RankingGrade.served_card_json,
            ).where(RankingGrade.surface == _ARENA_DUEL_SURFACE)
        )
    ).all()
    for raw_grader, graded_at, served_card in arena_rows:
        if not isinstance(served_card, Mapping):
            continue
        ans_dt = parse_utc_datetime(served_card.get("first_answered_at"))
        if ans_dt is None and not served_card.get("revised"):
            ans_dt = parse_utc_datetime(graded_at)
        raw_user = served_card.get("user_id")
        grader_token = (
            f"user:{raw_user}"
            if raw_user is not None
            else (str(raw_grader).strip() if raw_grader is not None else "")
        )
        for side in ("a", "b"):
            if str(served_card.get(f"draft_batch_{side}") or "").strip() != batch_id:
                continue
            ikey = str(served_card.get(f"draft_key_{side}") or "").strip()
            if ikey not in manifest_key_set:
                continue
            earliest_answered[ikey] = _min_dt(earliest_answered[ikey], ans_dt)
            if ans_dt is None:
                missing_first_answer_graders[ikey].add(grader_token)
                answered_by_item_grader[ikey].setdefault(grader_token, None)
            else:
                answered_by_item_grader[ikey][grader_token] = _min_dt(
                    answered_by_item_grader[ikey].get(grader_token), ans_dt
                )
            arena_counts[ikey] += 1
            if grader_token:
                grader_hashes[ikey].add(anonymize_grader_id(trial_key, grader_token))

    # 3. Classic & Arena first-shown timestamps (label-drafts-first-shown:%:{batch_id})
    fs_prefix = "label-drafts-first-shown:"
    fs_suffix = f":{batch_id}"
    first_shown_snaps = (
        await db.execute(
            select(DurableStateSnapshot.identity, DurableStateSnapshot.payload).where(
                DurableStateSnapshot.identity.like(f"{fs_prefix}%{fs_suffix}")
            )
        )
    ).all()
    for ident, payload in first_shown_snaps:
        if not isinstance(payload, Mapping):
            continue
        ident_str = str(ident or "")
        uid_part = (
            ident_str[len(fs_prefix) : -len(fs_suffix)]
            if ident_str.startswith(fs_prefix) and ident_str.endswith(fs_suffix)
            else ""
        )
        grader_id = f"user:{uid_part}" if uid_part else ""
        if grader_id:
            # Match private_card_drafts._load_first_shown: untracked unless explicitly True.
            classic_tracked_from_import_by_grader[grader_id] = (
                payload.get("tracked_from_import") is True
            )
            arena_tracked_from_import_by_grader[grader_id] = (
                payload.get("arena_tracked_from_import") is True
            )
        items_map = payload.get("items")
        if isinstance(items_map, Mapping):
            for ikey_raw, ts_raw in items_map.items():
                ikey = str(ikey_raw)
                if ikey in manifest_key_set:
                    parsed = parse_utc_datetime(ts_raw)
                    earliest_shown[ikey] = _min_dt(earliest_shown[ikey], parsed)
                    if grader_id and parsed is not None:
                        shown_by_item_grader[ikey][grader_id] = _min_dt(
                            shown_by_item_grader[ikey].get(grader_id), parsed
                        )
        arena_timed = payload.get("arena_timed")
        if isinstance(arena_timed, Mapping):
            for ikey_raw, ts_raw in arena_timed.items():
                ikey = str(ikey_raw)
                if ikey in manifest_key_set:
                    parsed = parse_utc_datetime(ts_raw)
                    if parsed is not None:
                        earliest_shown[ikey] = _min_dt(earliest_shown[ikey], parsed)
                        if grader_id:
                            arena_timed_by_grader.setdefault(grader_id, set()).add(ikey)
                            shown_by_item_grader[ikey][grader_id] = _min_dt(
                                shown_by_item_grader[ikey].get(grader_id), parsed
                            )
        elif isinstance(arena_timed, (list, tuple, set)):
            for ikey_raw in arena_timed:
                ikey = str(ikey_raw)
                if ikey in manifest_key_set and grader_id:
                    arena_timed_by_grader.setdefault(grader_id, set()).add(ikey)

    # 4. Arena profile dealt history & offer timestamps (taste-arena-profile:%)
    # Catches unanswered pre-seal Arena offers (#16490) even before grading.
    profile_prefix = "taste-arena-profile:"
    arena_profiles = (
        await db.execute(
            select(DurableStateSnapshot.identity, DurableStateSnapshot.payload).where(
                DurableStateSnapshot.identity.like(f"{profile_prefix}%")
            )
        )
    ).all()
    for ident, payload in arena_profiles:
        if not isinstance(payload, Mapping):
            continue
        ident_str = str(ident or "")
        uid_part = (
            ident_str[len(profile_prefix) :]
            if ident_str.startswith(profile_prefix)
            else ""
        )
        grader_id = f"user:{uid_part}" if uid_part else ""
        dealt_set, history_whole = arena_svc.dealt_draft_keys(dict(payload), batch_id)
        if grader_id:
            arena_history_whole_by_grader[grader_id] = history_whole
        for ikey in dealt_set:
            if ikey in manifest_key_set and grader_id:
                arena_dealt_by_grader.setdefault(grader_id, set()).add(ikey)
        offer_times = _extract_arena_offer_times(payload, batch_id, manifest_key_set)
        for ikey, offer_dt in offer_times.items():
            earliest_shown[ikey] = _min_dt(earliest_shown[ikey], offer_dt)
            if grader_id:
                arena_timed_by_grader.setdefault(grader_id, set()).add(ikey)
                shown_by_item_grader[ikey][grader_id] = _min_dt(
                    shown_by_item_grader[ikey].get(grader_id), offer_dt
                )

    # 5. Deterministic classification & aggregate counts.
    counts: dict[str, int] = {status: 0 for status in BENCHMARK_STATUSES}
    audit_items_temp: list[dict[str, Any]] = []
    answered_item_count = 0
    for ikey in manifest_keys:
        shown_dt = earliest_shown[ikey]
        ans_dt = earliest_answered[ikey]
        if ans_dt is not None:
            answered_item_count += 1
        grader_answers = answered_by_item_grader[ikey]
        missing_ans_graders = missing_first_answer_graders[ikey]
        untracked_arena = False
        grader_timeline_verified = False
        if grader_answers:
            all_graders_ok = True
            for g_id, g_ans_dt in grader_answers.items():
                g_untracked_arena = (
                    bool(g_id)
                    and (ikey not in arena_timed_by_grader.get(g_id, set()))
                    and (
                        ikey in arena_dealt_by_grader.get(g_id, set())
                        or (
                            g_id in arena_history_whole_by_grader
                            and not arena_history_whole_by_grader[g_id]
                            and not arena_tracked_from_import_by_grader.get(g_id, False)
                        )
                    )
                )
                if g_untracked_arena:
                    untracked_arena = True
                    all_graders_ok = False
                    continue
                if not g_id or g_ans_dt is None or g_id in missing_ans_graders:
                    all_graders_ok = False
                    continue
                if not classic_tracked_from_import_by_grader.get(g_id, False):
                    all_graders_ok = False
                    continue
                g_shown_dt = shown_by_item_grader[ikey].get(g_id)
                if g_shown_dt is None or not (sealed_dt < g_shown_dt <= g_ans_dt):
                    all_graders_ok = False
            grader_timeline_verified = all_graders_ok
        else:
            # No answer yet; still record if any grader has an untimed Arena deal.
            for g_id, dealt_keys in arena_dealt_by_grader.items():
                if ikey in dealt_keys and ikey not in arena_timed_by_grader.get(g_id, set()):
                    untracked_arena = True
                    break

        status = classify_benchmark_item(
            is_historical_backfill=is_historical,
            sealed_at=sealed_dt,
            earliest_first_shown_at=shown_dt,
            answered_at=ans_dt,
            untracked_arena_deal=untracked_arena,
            grader_timeline_verified=grader_timeline_verified,
        )
        counts[status] += 1
        audit_items_temp.append(
            {
                "item_key": ikey,
                "status": status,
                "earliest_first_shown_at": shown_dt.isoformat() if shown_dt else None,
                "answered_at": ans_dt.isoformat() if ans_dt else None,
                "untracked_arena_deal": untracked_arena,
                "grader_timeline_verified": grader_timeline_verified,
                "classic_grade_count": classic_counts[ikey],
                "arena_grade_count": arena_counts[ikey],
                "anonymized_grader_hashes": sorted(grader_hashes[ikey]),
            }
        )

    # Completion measures actual answer coverage across all items independently
    # of classification (so unanswered contaminated/historical trials stay incomplete).
    complete = answered_item_count == len(manifest_keys)
    if include_sealed_items and not complete and not allow_incomplete_sealed:
        raise PermissionError(
            "Sealed forecasts are withheld on active/incomplete trials for read-only callers."
        )

    emit_sealed = bool(include_sealed_items and (complete or allow_incomplete_sealed))
    items_out: dict[str, dict[str, Any]] = {}
    for entry in audit_items_temp:
        ikey = entry["item_key"]
        if emit_sealed:
            entry = {**entry, "sealed_item": dict(sealed_items_raw[ikey])}
        items_out[ikey] = entry

    return {
        "schema_version": BENCHMARK_AUDIT_SCHEMA_VERSION,
        "trial_key": row_dict["trial_key"],
        "batch_id": batch_id,
        "snapshot_id": row_dict["snapshot_id"],
        "manifest_sha256": row_dict["manifest_sha256"],
        "digest_verified": True,
        "is_historical_backfill": is_historical,
        "provenance_mode": provenance_mode_for(is_historical),
        "sealed_at": sealed_iso,
        "frozen_at": format_utc_iso(row_dict.get("frozen_at")),
        "historical_frozen_at": format_utc_iso(row_dict.get("historical_frozen_at")),
        "item_count": int(row_dict["item_count"]),
        "complete": complete,
        "blind_credit_eligible": 0 if is_historical else counts["blind_verified"],
        "sealed_forecasts_withheld": not emit_sealed,
        "counts": counts,
        "items": items_out,
    }
