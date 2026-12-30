"""Read-only benchmark export and write-once seal routes for research trials (#16355).

Auth:
- ``GET`` endpoints accept ``ADMIN_READONLY_TOKEN`` (minimum 32 chars,
  ``allow_readonly=True``), ``ADMIN_TOKEN``, or an authenticated admin/owner
  account. Anonymous, reader, friend, and labeler callers get ``403``.
- ``POST`` endpoint rejects ``ADMIN_READONLY_TOKEN`` (``allow_readonly=False``)
  and accepts only ``ADMIN_TOKEN`` or an authenticated owner account.
- Every response sets ``Cache-Control: private, no-store``.
- Unsealed ``GET`` calls (default ``include_sealed=false``) never even select
  ``sealed_payload`` from PostgreSQL.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import admin_utils
from app.services.database import get_db, get_db_rw
from app.services.trial_manifests import (
    audit_trial_manifest_benchmark,
    export_trial_manifest,
    list_unsealed_trial_manifests,
    seal_trial_manifest,
)
from app.utils.trial_manifest_contract import (
    SCHEMA_VERSION,
    ManifestConflictError,
    ManifestDigestMismatchError,
    ManifestIntegrityError,
    ManifestNotFoundError,
    ManifestValidationError,
    validate_sealed_items,
)

PRIVATE = {"Cache-Control": "private, no-store"}

router = APIRouter()


class SealTrialManifestIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)

    trial_key: str = Field(..., min_length=2, max_length=120)
    batch_id: str = Field(..., min_length=2, max_length=120)
    snapshot_id: str = Field(..., min_length=1, max_length=120)
    schema_version: str = Field(SCHEMA_VERSION, min_length=1, max_length=40)
    item_count: int = Field(..., ge=1)
    is_historical_backfill: bool = False
    historical_frozen_at: str | None = Field(None, max_length=64)
    manifest_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    public_metadata: dict[str, Any] = Field(default_factory=dict)
    sealed_payload: dict[str, Any]

    @model_validator(mode="after")
    def check_sealed_items_alignment(self) -> "SealTrialManifestIn":
        try:
            validate_sealed_items(self.item_count, self.sealed_payload)
        except ManifestValidationError as exc:
            raise ValueError(str(exc)) from exc
        return self


@router.get("/admin/ranking/evals/manifests")
async def list_trial_manifests_endpoint(
    request: Request,
    response: Response,
    batch_id: str | None = Query(None, max_length=120),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only list of unsealed research trial manifest metadata."""
    admin_utils._check_admin_secret(request=request, allow_readonly=True)
    response.headers.update(PRIVATE)
    rows = await list_unsealed_trial_manifests(db, batch_id=batch_id, limit=limit)
    return {"count": len(rows), "manifests": rows}


@router.get("/admin/ranking/evals/manifests/{trial_key}")
async def export_trial_manifest_endpoint(
    trial_key: str,
    request: Request,
    response: Response,
    include_sealed: bool = Query(False),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only export of one trial manifest; sealed payload is opt-in and digest-verified."""
    admin_utils._check_admin_secret(request=request, allow_readonly=True)
    response.headers.update(PRIVATE)
    try:
        return await export_trial_manifest(
            db,
            trial_key,
            include_sealed=include_sealed is True,
        )
    except ManifestNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc), headers=PRIVATE) from exc
    except ManifestIntegrityError as exc:
        raise HTTPException(status_code=500, detail=str(exc), headers=PRIVATE) from exc


def _is_readonly_token_caller(request: Request) -> bool:
    """True when request authenticated solely via ``ADMIN_READONLY_TOKEN``."""
    import os

    admin_token = os.getenv("ADMIN_TOKEN") or os.getenv("ADMIN_SECRET")
    presented = admin_utils.bearer_credentials(request)
    if admin_token and admin_utils._tokens_match(presented, admin_token):
        return False
    if admin_utils.account_admin_email(request):
        return False
    readonly_expected = admin_utils._valid_readonly_token()
    return bool(
        readonly_expected and admin_utils._tokens_match(presented, readonly_expected)
    )


@router.get("/admin/ranking/evals/manifests/{trial_key}/benchmark")
async def benchmark_trial_manifest_endpoint(
    trial_key: str,
    request: Request,
    response: Response,
    include_sealed_items: bool = Query(False),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only joined benchmark audit across Classic + Arena grades and exposure logs."""
    admin_utils._check_admin_secret(request=request, allow_readonly=True)
    response.headers.update(PRIVATE)
    is_readonly = _is_readonly_token_caller(request)
    try:
        return await audit_trial_manifest_benchmark(
            db,
            trial_key,
            include_sealed_items=include_sealed_items is True,
            allow_incomplete_sealed=not is_readonly,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc), headers=PRIVATE) from exc
    except ManifestNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc), headers=PRIVATE) from exc
    except ManifestIntegrityError as exc:
        raise HTTPException(status_code=500, detail=str(exc), headers=PRIVATE) from exc


@router.post("/admin/ranking/evals/manifests")
async def seal_trial_manifest_endpoint(
    body: SealTrialManifestIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """Write-once seal of one immutable research trial manifest."""
    if admin_utils.account_access_level(request) is not None:
        admin_utils.require_owner_account(request)
        created_by = f"owner:{admin_utils.account_user_id(request)}"
    else:
        admin_utils._check_admin_secret(
            request=request, allow_account=False, allow_readonly=False
        )
        created_by = "admin_token"
    response.headers.update(PRIVATE)
    try:
        manifest, already_sealed = await seal_trial_manifest(
            db,
            trial_key=body.trial_key,
            batch_id=body.batch_id,
            snapshot_id=body.snapshot_id,
            schema_version=body.schema_version,
            item_count=body.item_count,
            is_historical_backfill=body.is_historical_backfill,
            historical_frozen_at=body.historical_frozen_at,
            expected_sha256=body.manifest_sha256,
            public_metadata=body.public_metadata,
            sealed_payload=body.sealed_payload,
            created_by=created_by,
            commit=True,
        )
    except (ManifestDigestMismatchError, ManifestValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=PRIVATE) from exc
    except ManifestConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc), headers=PRIVATE) from exc
    return {"already_sealed": already_sealed, "manifest": manifest}
