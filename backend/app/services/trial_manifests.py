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

from app.models.models import ResearchTrialManifest
from app.utils.trial_manifest_contract import (
    SCHEMA_VERSION,
    ManifestConflictError,
    ManifestIntegrityError,
    ManifestNotFoundError,
    format_utc_iso,
    project_sealed_manifest,
    project_unsealed_manifest,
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
