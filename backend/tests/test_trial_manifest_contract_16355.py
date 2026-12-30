"""Unit and HTTP auth tests for #16355 immutable research trial manifests."""

from __future__ import annotations

import hashlib
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.main import app
from app.routes import admin_trial_manifests as route_mod
from app.routes import admin_utils
from app.services.database import get_db, get_db_rw
from app.utils import trial_manifest_contract as contract
from scripts.evals import export_trial_manifest as cli_mod

# Use invented names only (repo hygiene).
FROZEN_T0 = datetime(2024, 5, 1, 12, 0, 0, tzinfo=timezone.utc)
ADMIN_TOKEN = "invented-admin-" + "x" * 32
READONLY_TOKEN = "invented-ro-" + "r" * 32
SHORT_RO_TOKEN = "too-short"
SEALED_SENTINEL = "SEALED_ARM_ALPHA_GROUND_TRUTH_9981"


def _base_kwargs(**overrides) -> dict:
    kw = {
        "trial_key": "harbor-wave-12-a",
        "batch_id": "harbor-wave-12",
        "snapshot_id": "snap-harbor-001",
        "item_count": 2,
        "public_metadata": {"wave": 12, "surface": "classic"},
        "sealed_payload": {
            "items": {
                "h-0": {
                    "item_key": "h-0",
                    "arm": SEALED_SENTINEL,
                    "generator_family": "fam_a",
                    "frozen_scores": {"score": 0.72, "rank": 1},
                },
                "h-1": {
                    "item_key": "h-1",
                    "arm": "arm_beta",
                    "generator_family": "fam_b",
                    "frozen_scores": {"score": 0.61, "rank": 2},
                },
            }
        },
        "is_historical_backfill": False,
        "historical_frozen_at": None,
        "created_by": "owner:1",
    }
    kw.update(overrides)
    return kw


def test_canonical_digest_is_deterministic_and_sensitive_to_every_field():
    v1 = contract.validate_trial_manifest_input(**_base_kwargs())
    # Reordered dict keys yield identical SHA-256.
    v2 = contract.validate_trial_manifest_input(
        **_base_kwargs(
            public_metadata={"surface": "classic", "wave": 12},
            sealed_payload={
                "items": {
                    "h-1": {
                        "item_key": "h-1",
                        "frozen_scores": {"rank": 2, "score": 0.61},
                        "generator_family": "fam_b",
                        "arm": "arm_beta",
                    },
                    "h-0": {
                        "item_key": "h-0",
                        "frozen_scores": {"rank": 1, "score": 0.72},
                        "generator_family": "fam_a",
                        "arm": SEALED_SENTINEL,
                    },
                }
            },
        )
    )
    assert v1.manifest_sha256 == v2.manifest_sha256
    assert contract.SHA256_RE.match(v1.manifest_sha256)

    # Supplying the matching digest succeeds; any 1-char mismatch raises.
    v3 = contract.validate_trial_manifest_input(
        **_base_kwargs(expected_sha256=v1.manifest_sha256)
    )
    assert v3.manifest_sha256 == v1.manifest_sha256

    bad_digest = ("0" if v1.manifest_sha256[0] != "0" else "1") + v1.manifest_sha256[1:]
    with pytest.raises(contract.ManifestDigestMismatchError):
        contract.validate_trial_manifest_input(**_base_kwargs(expected_sha256=bad_digest))

    with pytest.raises(contract.ManifestDigestMismatchError):
        contract.validate_trial_manifest_input(**_base_kwargs(expected_sha256="NOT-HEX"))

    # Mutating any single immutable field changes the digest.
    for mutation in (
        {"trial_key": "harbor-wave-12-b"},
        {"batch_id": "harbor-wave-13"},
        {"snapshot_id": "snap-harbor-002"},
        {"item_count": 3, "sealed_payload": {"items": {"h-0": {"item_key": "h-0", "arm": "a"}, "h-1": {"item_key": "h-1", "arm": "b"}, "h-2": {"item_key": "h-2", "arm": "c"}}}},
        {"public_metadata": {"wave": 13, "surface": "classic"}},
        {"sealed_payload": {"items": {"h-0": {"item_key": "h-0", "arm": "other"}, "h-1": {"item_key": "h-1", "arm": "arm_beta"}}}},
    ):
        alt = contract.validate_trial_manifest_input(**_base_kwargs(**mutation))
        assert alt.manifest_sha256 != v1.manifest_sha256


def test_validation_rejects_nan_bad_provenance_and_forbidden_public_keys():
    with pytest.raises(contract.ManifestValidationError, match="canonical JSON"):
        contract.validate_trial_manifest_input(
            **_base_kwargs(sealed_payload={"score": float("nan")})
        )

    # Live manifest cannot supply historical_frozen_at.
    with pytest.raises(contract.ManifestValidationError, match="Live manifests"):
        contract.validate_trial_manifest_input(
            **_base_kwargs(
                is_historical_backfill=False,
                historical_frozen_at=FROZEN_T0.isoformat(),
            )
        )

    # Historical backfill requires valid historical_frozen_at.
    with pytest.raises(contract.ManifestValidationError, match="Historical backfill"):
        contract.validate_trial_manifest_input(
            **_base_kwargs(is_historical_backfill=True, historical_frozen_at=None)
        )

    hist = contract.validate_trial_manifest_input(
        **_base_kwargs(
            is_historical_backfill=True,
            historical_frozen_at=FROZEN_T0.isoformat(),
        )
    )
    assert hist.is_historical_backfill is True
    assert hist.historical_frozen_at == FROZEN_T0

    # Forbidden sealed keys caught at top-level AND nested inside lists/dicts.
    for bad_meta in (
        {"arm": "a"},
        {"meta": {"frozen_scores": {"x": 1}}},
        {"items": [{"ground_truth": True}]},
        {"deep": {"nested": {"story_cluster_ids": ["c1"]}}},
    ):
        with pytest.raises(
            contract.ManifestValidationError, match="forbidden sealed keys"
        ):
            contract.validate_trial_manifest_input(
                **_base_kwargs(public_metadata=bad_meta)
            )


def test_projections_and_tamper_detection():
    validated = contract.validate_trial_manifest_input(**_base_kwargs())
    row = {
        "trial_key": validated.trial_key,
        "batch_id": validated.batch_id,
        "snapshot_id": validated.snapshot_id,
        "schema_version": validated.schema_version,
        "manifest_sha256": validated.manifest_sha256,
        "item_count": validated.item_count,
        "is_historical_backfill": validated.is_historical_backfill,
        "public_metadata": validated.public_metadata,
        "sealed_payload": validated.sealed_payload,
        "frozen_at": FROZEN_T0,
        "historical_frozen_at": None,
        "created_by": validated.created_by,
    }
    assert contract.verify_row_digest(row) is True

    unsealed = contract.project_unsealed_manifest(row)
    assert "sealed_payload" not in unsealed
    assert SEALED_SENTINEL not in str(unsealed)
    assert unsealed["sealed"] is True
    assert unsealed["manifest_sha256"] == validated.manifest_sha256

    sealed = contract.project_sealed_manifest(row, digest_verified=True)
    assert sealed["digest_verified"] is True
    assert SEALED_SENTINEL in str(sealed["sealed_payload"])

    # Tampering with any field fails verify_row_digest.
    tampered = deepcopy(row)
    tampered["sealed_payload"]["items"]["h-0"]["arm"] = "tampered"
    assert contract.verify_row_digest(tampered) is False

    tampered_count = deepcopy(row)
    tampered_count["item_count"] = 99
    assert contract.verify_row_digest(tampered_count) is False


@pytest.mark.asyncio
async def test_route_auth_matrix_and_fail_closed_responses(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_TOKEN)

    validated = contract.validate_trial_manifest_input(**_base_kwargs())
    unsealed_doc = contract.project_unsealed_manifest(
        {
            "trial_key": validated.trial_key,
            "batch_id": validated.batch_id,
            "snapshot_id": validated.snapshot_id,
            "schema_version": validated.schema_version,
            "manifest_sha256": validated.manifest_sha256,
            "item_count": validated.item_count,
            "is_historical_backfill": False,
            "public_metadata": validated.public_metadata,
            "frozen_at": FROZEN_T0,
            "historical_frozen_at": None,
            "created_by": "admin_token",
        }
    )

    monkeypatch.setattr(
        route_mod,
        "list_unsealed_trial_manifests",
        AsyncMock(return_value=[unsealed_doc]),
    )
    monkeypatch.setattr(
        route_mod,
        "export_trial_manifest",
        AsyncMock(return_value=unsealed_doc),
    )
    monkeypatch.setattr(
        route_mod,
        "seal_trial_manifest",
        AsyncMock(return_value=(unsealed_doc, False)),
    )

    async def _fake_db():
        yield SimpleNamespace()

    app.dependency_overrides[get_db] = _fake_db
    app.dependency_overrides[get_db_rw] = _fake_db
    try:
        base = "/api/admin/ranking/evals/manifests"
        body = {
            "trial_key": validated.trial_key,
            "batch_id": validated.batch_id,
            "snapshot_id": validated.snapshot_id,
            "item_count": validated.item_count,
            "public_metadata": validated.public_metadata,
            "sealed_payload": validated.sealed_payload,
            "manifest_sha256": validated.manifest_sha256,
        }

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Anonymous refused everywhere.
            assert (await client.get(base)).status_code == 403
            assert (await client.get(f"{base}/{validated.trial_key}")).status_code == 403
            assert (await client.post(base, json=body)).status_code == 403

            # Grader / friend / reader accounts refused everywhere.
            for lvl in ("reader", "friend", "labeler"):
                monkeypatch.setattr(
                    admin_utils, "account_access_level", lambda _r, l=lvl: l
                )
                assert (await client.get(base)).status_code == 403
                assert (await client.post(base, json=body)).status_code == 403

            # Reset account to None for bearer-token checks.
            monkeypatch.setattr(admin_utils, "account_access_level", lambda _r: None)

            # ADMIN_READONLY_TOKEN may GET (with private, no-store), NEVER POST.
            ro_headers = {"Authorization": f"Bearer {READONLY_TOKEN}"}
            r_list = await client.get(base, headers=ro_headers)
            assert r_list.status_code == 200
            assert r_list.headers["cache-control"] == "private, no-store"
            assert SEALED_SENTINEL not in r_list.text

            r_get = await client.get(
                f"{base}/{validated.trial_key}", headers=ro_headers
            )
            assert r_get.status_code == 200
            assert SEALED_SENTINEL not in r_get.text

            assert (
                await client.post(base, json=body, headers=ro_headers)
            ).status_code == 403

            # Short ADMIN_READONLY_TOKEN fails closed.
            monkeypatch.setenv("ADMIN_READONLY_TOKEN", SHORT_RO_TOKEN)
            assert (
                await client.get(
                    base, headers={"Authorization": f"Bearer {SHORT_RO_TOKEN}"}
                )
            ).status_code == 403
            monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_TOKEN)

            # ADMIN_TOKEN can POST write-once manifest.
            ad_headers = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
            r_post = await client.post(base, json=body, headers=ad_headers)
            assert r_post.status_code == 200
            assert r_post.json()["already_sealed"] is False

            # Conflict -> 409, digest mismatch -> 422, integrity fail -> 500.
            monkeypatch.setattr(
                route_mod,
                "seal_trial_manifest",
                AsyncMock(side_effect=contract.ManifestConflictError("conflict")),
            )
            assert (
                await client.post(base, json=body, headers=ad_headers)
            ).status_code == 409

            monkeypatch.setattr(
                route_mod,
                "seal_trial_manifest",
                AsyncMock(side_effect=contract.ManifestDigestMismatchError("bad sha")),
            )
            assert (
                await client.post(base, json=body, headers=ad_headers)
            ).status_code == 422

            monkeypatch.setattr(
                route_mod,
                "export_trial_manifest",
                AsyncMock(side_effect=contract.ManifestIntegrityError("tampered")),
            )
            assert (
                await client.get(
                    f"{base}/{validated.trial_key}?include_sealed=true",
                    headers=ro_headers,
                )
            ).status_code == 500

            # Owner account can POST and GET.
            monkeypatch.setattr(admin_utils, "account_access_level", lambda _r: "owner")
            monkeypatch.setattr(admin_utils, "account_user_id", lambda _r: 1)
            monkeypatch.setattr(
                admin_utils, "account_admin_email", lambda _r: "owner@example.com"
            )
            monkeypatch.setattr(
                route_mod,
                "seal_trial_manifest",
                AsyncMock(return_value=(unsealed_doc, True)),
            )
            r_owner = await client.post(base, json=body)
            assert r_owner.status_code == 200
            assert r_owner.json()["already_sealed"] is True
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_db_rw, None)


def test_cli_export_requires_trial_key_for_sealed_or_verify():
    with pytest.raises(SystemExit):
        cli_mod.main(["--include-sealed"])
    with pytest.raises(SystemExit):
        cli_mod.main(["--verify-only"])
    # Sanity check hashlib imported cleanly for callers verifying hex length.
    assert len(hashlib.sha256(b"x").hexdigest()) == 64


def test_missing_forecast_count_and_key_alignment_rejected():
    # item_count=2 with only 1 item.
    one_item = {
        "items": {"h-0": {"item_key": "h-0", "arm": SEALED_SENTINEL}}
    }
    with pytest.raises(
        contract.ManifestValidationError,
        match=r"item_count \(2\) does not match len\(sealed_payload\['items'\]\) \(1\)",
    ):
        contract.validate_trial_manifest_input(
            **_base_kwargs(item_count=2, sealed_payload=one_item)
        )

    # item_count=50 with 49 items (Checker's exact replay).
    forty_nine = {
        "items": {
            f"h-{i}": {"item_key": f"h-{i}", "arm": "arm_alpha"}
            for i in range(49)
        }
    }
    with pytest.raises(
        contract.ManifestValidationError,
        match=r"item_count \(50\) does not match len\(sealed_payload\['items'\]\) \(49\)",
    ):
        contract.validate_trial_manifest_input(
            **_base_kwargs(item_count=50, sealed_payload=forty_nine)
        )

    # Mismatched map key vs inner item_key.
    mismatched_key = {
        "items": {
            "h-0": {"item_key": "h-0", "arm": "arm_alpha"},
            "h-1": {"item_key": "h-wrong", "arm": "arm_beta"},
        }
    }
    with pytest.raises(
        contract.ManifestValidationError,
        match=r"must match map key 'h-1'",
    ):
        contract.validate_trial_manifest_input(
            **_base_kwargs(item_count=2, sealed_payload=mismatched_key)
        )

    # Missing inner item_key.
    missing_inner_key = {
        "items": {
            "h-0": {"arm": "arm_alpha"},
            "h-1": {"item_key": "h-1", "arm": "arm_beta"},
        }
    }
    with pytest.raises(
        contract.ManifestValidationError,
        match=r"must match map key 'h-0'",
    ):
        contract.validate_trial_manifest_input(
            **_base_kwargs(item_count=2, sealed_payload=missing_inner_key)
        )

    # Missing items mapping.
    with pytest.raises(
        contract.ManifestValidationError,
        match=r"non-empty 'items' mapping",
    ):
        contract.validate_trial_manifest_input(
            **_base_kwargs(item_count=1, sealed_payload={"other": 1})
        )

    # FastAPI request model rejects incomplete and mismatched payloads directly.
    with pytest.raises(ValueError, match="does not match"):
        route_mod.SealTrialManifestIn(
            trial_key="harbor-wave-12-a",
            batch_id="harbor-wave-12",
            snapshot_id="snap-harbor-001",
            item_count=2,
            sealed_payload=one_item,
        )
    with pytest.raises(ValueError, match="must match map key"):
        route_mod.SealTrialManifestIn(
            trial_key="harbor-wave-12-a",
            batch_id="harbor-wave-12",
            snapshot_id="snap-harbor-001",
            item_count=2,
            sealed_payload=mismatched_key,
        )
