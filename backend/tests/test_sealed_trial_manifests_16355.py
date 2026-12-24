"""Tests for #16355: write-once sealed pre-offer manifests, first_shown_at, and export."""

from __future__ import annotations

import hashlib
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from app.main import app
from app.models.models import RankingGrade
from app.routes import admin_ranking_eval as routes, admin_utils
from app.services import private_card_drafts as drafts
from app.utils.durable_state import EnvelopeRead
from tests.test_daily_real_card_label_set_14562 import _install_auth_and_db, _setup_db

ROOT = "/api/admin/ranking/label"
IMPORT = ROOT + "/drafts/import"
BATCH = "label-drafts-vault16355"
SEAL = ROOT + "/drafts/" + BATCH + "/seal-manifest"
DETAIL = ROOT + "/batch/" + BATCH
LIST = ROOT + "/batches?cu_inbox=1&fun_compare=1"
SUMMARY = ROOT + "/summary?batch_id=" + BATCH
EXPORT = ROOT + "/answers-export?batch_id=" + BATCH
EXPORT_SEALED = EXPORT + "&include_sealed_manifest=true"
WRITE = ROOT + "/answers"
ADMIN = "invented-write-" + "x" * 32
READ = "invented-read-" + "a" * 32

T0 = datetime(2025, 11, 10, 12, 0, 0, tzinfo=timezone.utc)


def _invented_batch(n: int = 2, batch_id: str = BATCH) -> dict:
    return {
        "batch_id": batch_id,
        "drafts": [
            {
                "draft_id": f"vault-{i}",
                "card": {
                    "prompt_text": f"Will synthetic harbor event {i} happen?",
                    "sub_text": "",
                    "category": "culture",
                    "preview_rows": [],
                },
            }
            for i in range(n)
        ],
    }


def _invented_manifest(
    *,
    snapshot_id: str = "snap-16355-a",
    is_historical_backfill: bool = False,
    frozen_at: str | None = None,
    manifest_sha256: str | None = None,
    arm: str = "arm_alpha",
) -> dict:
    payload: dict = {
        "snapshot_id": snapshot_id,
        "is_historical_backfill": is_historical_backfill,
        "items": {
            "vault-0": {
                "item_key": "vault-0",
                "arm": arm,
                "generator_family": "gen_family_one",
                "atom_ids": ["atom-001"],
                "story_cluster_ids": ["cluster-001"],
                "frozen_scores": {"e1": 0.72, "rank": 1},
            },
            "vault-1": {
                "item_key": "vault-1",
                "arm": "arm_beta",
                "generator_family": "gen_family_two",
                "atom_ids": ["atom-002"],
                "story_cluster_ids": ["cluster-002"],
                "frozen_scores": {"e1": 0.64, "rank": 2},
            },
        },
    }
    if frozen_at is not None:
        payload["frozen_at"] = frozen_at
    if manifest_sha256 is not None:
        payload["manifest_sha256"] = manifest_sha256
    return payload


def _client(role: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer " + role},
    )


@pytest.fixture
def env(monkeypatch):
    db, owner, ordinary, other = _setup_db()
    other.access_level = "admin"
    db.commit()
    _install_auth_and_db(monkeypatch, db, {"o": owner, "h": ordinary, "a": other})
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READ)
    monkeypatch.setattr(admin_utils, "DEFAULT_ADMIN_USER_IDS", {owner.id})
    monkeypatch.setattr(
        routes.discover_round, "answered_between", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        routes.choice_service,
        "read_snapshot",
        AsyncMock(return_value=EnvelopeRead("missing", "durable")),
    )
    clock = {"now": T0}
    state: dict = {}

    def _now() -> datetime:
        return clock["now"]

    async def _get(_, identity, **kw):
        if identity not in state:
            return EnvelopeRead("missing", "durable")
        return EnvelopeRead("ok", "durable", envelope=state[identity])

    async def _save(_, envelope, *, expected_generation):
        assert envelope.source == "labeling"
        current = state[envelope.identity].generation if envelope.identity in state else None
        if expected_generation != current:
            return {"status": "cas-miss"}
        state[envelope.identity] = envelope
        return {"status": "ok"}

    monkeypatch.setattr(drafts.inbox, "utc_now", _now)
    monkeypatch.setattr(drafts.inbox, "read_snapshot", _get)
    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", _save)
    routes._reset_label_l1_caches_for_tests()
    try:
        yield db, state, clock, owner
    finally:
        routes._reset_label_l1_caches_for_tests()
        app.dependency_overrides.clear()
        db.close()


@pytest.mark.asyncio
async def test_seal_manifest_write_once_idempotent_and_auth_guards(env):
    _db, _state, clock, _owner = env
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch())).status_code == 200

    # Unauthorized roles refused with 403.
    for role in (READ, "h", "a", "unknown"):
        async with _client(role) as c:
            res = await c.post(SEAL, json=_invented_manifest())
            assert res.status_code == 403

    # Live seal rejects client-supplied frozen_at.
    async with _client(ADMIN) as c:
        bad = await c.post(
            SEAL, json=_invented_manifest(frozen_at="2025-11-01T00:00:00+00:00")
        )
        assert bad.status_code == 422

    # First live seal succeeds with server-stamped UTC frozen_at.
    clock["now"] = T0
    manifest = _invented_manifest()
    async with _client(ADMIN) as c:
        first = await c.post(SEAL, json=manifest)
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["batch_id"] == BATCH
        assert first_body["frozen_at"] == T0.isoformat()
        assert first_body["is_historical_backfill"] is False
        assert first_body["already_sealed"] is False
        assert len(first_body["manifest_sha256"]) == 64

    # Idempotent retry at a later clock returns 200 with the original frozen_at.
    clock["now"] = T0 + timedelta(minutes=5)
    async with _client("o") as c:
        retry = await c.post(SEAL, json=manifest)
        assert retry.status_code == 200
        retry_body = retry.json()
        assert retry_body["already_sealed"] is True
        assert retry_body["manifest_sha256"] == first_body["manifest_sha256"]
        assert retry_body["frozen_at"] == T0.isoformat()

    # Supplied manifest_sha256 mismatch is rejected with 422.
    # Validly digested changed items or snapshot_id rejected with 409.
    async with _client(ADMIN) as c:
        diff_sha = await c.post(
            SEAL, json=_invented_manifest(manifest_sha256="b" * 64)
        )
        assert diff_sha.status_code == 422
        diff_arm = await c.post(SEAL, json=_invented_manifest(arm="arm_changed"))
        assert diff_arm.status_code == 409
        diff_snap = await c.post(
            SEAL, json=_invented_manifest(snapshot_id="snap-other")
        )
        assert diff_snap.status_code == 409


@pytest.mark.asyncio
async def test_live_seal_refused_after_answers_and_no_grader_leakage(env):
    db, _state, clock, owner = env
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch())).status_code == 200

    # Grade one item first.
    clock["now"] = T0 + timedelta(minutes=1)
    async with _client("o") as c:
        assert (
            await c.post(
                WRITE,
                json={
                    "batch_id": BATCH,
                    "item_key": "vault-0",
                    "position": 1,
                    "answer": "keep",
                },
            )
        ).status_code == 200

    # Live seal after answers must fail closed with 409.
    async with _client(ADMIN) as c:
        res = await c.post(SEAL, json=_invented_manifest())
        assert res.status_code == 409

    # Historical backfill is allowed after answers, preserves explicit historical frozen_at.
    hist_ts = "2025-10-01T08:00:00+00:00"
    async with _client(ADMIN) as c:
        hist = await c.post(
            SEAL,
            json=_invented_manifest(
                is_historical_backfill=True, frozen_at=hist_ts
            ),
        )
        assert hist.status_code == 200, hist.text
        hist_body = hist.json()
        assert hist_body["is_historical_backfill"] is True
        assert hist_body["frozen_at"] == hist_ts

    # Zero leakage of sealed fields on grader-facing endpoints or default export.
    forbidden = (
        "sealed_manifest",
        "arm_alpha",
        "arm_beta",
        "gen_family_one",
        "atom-001",
        "cluster-001",
        "frozen_scores",
        hist_body["manifest_sha256"],
    )
    async with _client("o") as c:
        for url in (LIST, DETAIL, SUMMARY, EXPORT):
            r = await c.get(url)
            assert r.status_code == 200
            for marker in forbidden:
                assert marker not in r.text, f"Leaked {marker!r} on {url}"

    # Read-only token with include_sealed_manifest=true sees historical honesty flag.
    async with _client(READ) as c:
        exp = await c.get(EXPORT_SEALED)
        assert exp.status_code == 200
        body = exp.json()
        assert body["sealed_manifests"][BATCH]["is_historical_backfill"] is True
        assert body["sealed_manifests"][BATCH]["frozen_at"] == hist_ts
        assert body["sealed_manifests"][BATCH]["provenance_verified"] is False
        assert body["rows"][0]["provenance_verified"] is False
        expected_hash = (
            "grader:"
            + hashlib.sha256(f"user:{owner.id}".encode("utf-8")).hexdigest()[:12]
        )
        assert body["rows"][0]["grader_hash"] == expected_hash
        assert db.query(RankingGrade).count() == 1


@pytest.mark.asyncio
async def test_first_shown_at_write_once_and_provenance_verified_end_to_end(env):
    db, state, clock, owner = env
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch())).status_code == 200
        clock["now"] = T0
        sealed = await c.post(SEAL, json=_invented_manifest())
        assert sealed.status_code == 200
        sealed_sha = sealed.json()["manifest_sha256"]

    # Summary does NOT stamp first_shown_at items (initialized empty with tracked_from_import=True).
    clock["now"] = T0 + timedelta(seconds=10)
    async with _client("o") as c:
        assert (await c.get(SUMMARY)).status_code == 200
    fs_init = state[drafts._first_shown_identity(owner.id, BATCH)].payload
    assert fs_init["tracked_from_import"] is True
    assert fs_init["items"] == {}

    # First card serve stamps immutable first_shown_at at T0 + 30s.
    first_shown_ts = T0 + timedelta(seconds=30)
    clock["now"] = first_shown_ts
    async with _client("o") as c:
        detail_res = await c.get(DETAIL)
        assert detail_res.status_code == 200
        assert "manifest_sha256" not in detail_res.text
        assert "first_shown_at" not in detail_res.text

    # Repeat card serve at T0 + 120s must NOT overwrite first_shown_at.
    clock["now"] = T0 + timedelta(seconds=120)
    async with _client("o") as c:
        assert (await c.get(DETAIL)).status_code == 200

    # Grade both items at T0 + 180s (after first_shown_at).
    answered_ts = T0 + timedelta(seconds=180)
    clock["now"] = answered_ts
    async with _client("o") as c:
        for i, ans in enumerate(("great", "keep")):
            assert (
                await c.post(
                    WRITE,
                    json={
                        "batch_id": BATCH,
                        "item_key": f"vault-{i}",
                        "position": i + 1,
                        "answer": ans,
                    },
                )
            ).status_code == 200
    # Pin graded_at deterministically in sqlite test DB.
    for row in db.query(RankingGrade).all():
        row.graded_at = answered_ts
    db.commit()

    # Export with ADMIN_READONLY_TOKEN & include_sealed_manifest=true verifies provenance.
    async with _client(READ) as c:
        default_exp = await c.get(EXPORT)
        assert default_exp.status_code == 200
        assert "sealed_manifests" not in default_exp.json()
        assert default_exp.json()["rows"][0]["first_shown_at"] == first_shown_ts.isoformat()

        full_exp = await c.get(EXPORT_SEALED)
        assert full_exp.status_code == 200
        data = full_exp.json()
        sm = data["sealed_manifests"][BATCH]
        assert sm["manifest_sha256"] == sealed_sha
        assert sm["is_historical_backfill"] is False
        assert sm["frozen_at"] == T0.isoformat()
        assert sm["provenance_verified"] is True
        expected_hash = (
            "grader:"
            + hashlib.sha256(f"user:{owner.id}".encode("utf-8")).hexdigest()[:12]
        )
        assert len(data["rows"]) == 2
        for row in data["rows"]:
            assert row["first_shown_at"] == first_shown_ts.isoformat()
            assert row["first_answered_at"] == answered_ts.isoformat()
            assert row["answered_at"] == answered_ts.isoformat()
            assert row["grader_hash"] == expected_hash
            assert row["provenance_verified"] is True

        # Non-draft branch accepts include_sealed_manifest cleanly with empty map.
        non_draft = await c.get(ROOT + "/answers-export?include_sealed_manifest=true")
        assert non_draft.status_code == 200
        assert non_draft.json()["sealed_manifests"] == {}


@pytest.mark.asyncio
async def test_first_shown_cas_retry_and_provenance_clock_violation(env, monkeypatch):
    db, state, clock, owner = env
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch(1))).status_code == 200
        clock["now"] = T0
        single_manifest = _invented_manifest()
        single_manifest["items"] = {"vault-0": single_manifest["items"]["vault-0"]}
        assert (await c.post(SEAL, json=single_manifest)).status_code == 200

    # Simulate one transient cas-miss before succeeding.
    orig_save = drafts.inbox.publish_cas_snapshot_in_txn
    attempts = {"count": 0}

    async def _flaky_save(session, envelope, *, expected_generation):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return {"status": "cas-miss"}
        return await orig_save(session, envelope, expected_generation=expected_generation)

    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", _flaky_save)
    clock["now"] = T0 + timedelta(seconds=15)
    async with _client("o") as c:
        assert (await c.get(DETAIL)).status_code == 200
    assert attempts["count"] == 2
    assert drafts._first_shown_identity(owner.id, BATCH) in state

    # Pure provenance ordering check: frozen_at < first_shown_at <= first_answered_at.
    assert drafts.is_provenance_verified(
        is_historical_backfill=False,
        frozen_at=T0,
        first_shown_at=T0 + timedelta(seconds=1),
        first_answered_at=T0 + timedelta(seconds=1),
    ) is True
    assert drafts.is_provenance_verified(
        is_historical_backfill=False,
        frozen_at=T0,
        first_shown_at=T0,
        first_answered_at=T0 + timedelta(seconds=10),
    ) is False
    assert drafts.is_provenance_verified(
        is_historical_backfill=False,
        frozen_at=T0,
        first_shown_at=T0 + timedelta(seconds=20),
        first_answered_at=T0 + timedelta(seconds=10),
    ) is False
    assert drafts.is_provenance_verified(
        is_historical_backfill=False,
        frozen_at=T0,
        first_shown_at=None,
        first_answered_at=T0 + timedelta(seconds=10),
    ) is False
    assert drafts.is_provenance_verified(
        is_historical_backfill=True,
        frozen_at=T0 - timedelta(days=1),
        first_shown_at=T0,
        first_answered_at=T0 + timedelta(seconds=10),
    ) is False
    # Verify manifest items stored cleanly without mutating caller payload.
    assert deepcopy(single_manifest["items"]["vault-0"]["arm"]) == "arm_alpha"
    assert db.query(RankingGrade).count() == 0


@pytest.mark.asyncio
async def test_incomplete_live_seal_mismatched_digest_and_preimport_guards(env):
    db, state, clock, owner = env

    # 2-draft batch: sealing only item 1 after import with is_historical_backfill=False -> 422.
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch(2))).status_code == 200
        partial = _invented_manifest()
        partial["items"] = {"vault-0": partial["items"]["vault-0"]}
        assert (await c.post(SEAL, json=partial)).status_code == 422

        # Mismatched item_key vs draft_id key -> 422.
        bad_key = _invented_manifest()
        bad_key["items"]["vault-0"]["item_key"] = "vault-wrong"
        assert (await c.post(SEAL, json=bad_key)).status_code == 422

        # Mismatched supplied manifest_sha256 before sealing -> 422.
        assert (
            await c.post(SEAL, json=_invented_manifest(manifest_sha256="c" * 64))
        ).status_code == 422

    # Inject partial non-historical manifest covering only vault-0 directly into store.
    from app.utils.durable_state import DurableEnvelope, checksum_payload, generation_for

    partial_items = {"vault-0": _invented_manifest()["items"]["vault-0"]}
    canonical = {
        "batch_id": BATCH,
        "snapshot_id": "snap-partial",
        "is_historical_backfill": False,
        "items": partial_items,
    }
    state[drafts._sealed_manifest_identity(owner.id, BATCH)] = DurableEnvelope.build(
        identity=drafts._sealed_manifest_identity(owner.id, BATCH),
        schema_version=drafts.SEALED_MANIFEST_VERSION,
        source="labeling",
        generation=generation_for(T0),
        generated_at=T0,
        payload={
            **canonical,
            "manifest_sha256": checksum_payload(canonical),
            "frozen_at": T0.isoformat(),
        },
    )

    clock["now"] = T0 + timedelta(seconds=30)
    async with _client("o") as c:
        assert (await c.get(DETAIL)).status_code == 200
    answered_ts = T0 + timedelta(seconds=90)
    clock["now"] = answered_ts
    async with _client("o") as c:
        for i in range(2):
            assert (
                await c.post(
                    WRITE,
                    json={
                        "batch_id": BATCH,
                        "item_key": f"vault-{i}",
                        "position": i + 1,
                        "answer": "keep",
                    },
                )
            ).status_code == 200
    for row in db.query(RankingGrade).all():
        row.graded_at = answered_ts
    db.commit()

    async with _client(READ) as c:
        exp = await c.get(EXPORT_SEALED)
        assert exp.status_code == 200
        body = exp.json()
        by_key = {r["item_key"]: r for r in body["rows"]}
        assert by_key["vault-0"]["provenance_verified"] is True
        assert by_key["vault-1"]["provenance_verified"] is False
        assert body["sealed_manifests"][BATCH]["provenance_verified"] is False


@pytest.mark.asyncio
async def test_preimport_live_seal_blocks_mismatched_import_and_allows_match(env):
    _db, _state, clock, _owner = env
    pre_batch_id = "label-drafts-preseal16355"
    pre_seal_url = ROOT + "/drafts/" + pre_batch_id + "/seal-manifest"

    clock["now"] = T0
    async with _client(ADMIN) as c:
        # Pre-import seal for vault-0 and vault-1 with matching canonical SHA-256.
        manifest = _invented_manifest(snapshot_id="snap-preseal")
        sealed = await c.post(pre_seal_url, json=manifest)
        assert sealed.status_code == 200

        # Mismatched draft import (only 1 item or different draft_id) -> 409.
        mismatched = _invented_batch(1, batch_id=pre_batch_id)
        assert (await c.post(IMPORT, json=mismatched)).status_code == 409

        # Matching draft import -> 200.
        matching = _invented_batch(2, batch_id=pre_batch_id)
        assert (await c.post(IMPORT, json=matching)).status_code == 200


@pytest.mark.asyncio
async def test_first_shown_fails_closed_on_write_error_and_cas_exhaustion(
    env, monkeypatch
):
    db, state, clock, owner = env
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch(2))).status_code == 200

    orig_save = drafts.inbox.publish_cas_snapshot_in_txn
    orig_read = drafts.inbox.read_snapshot
    fs_identity = drafts._first_shown_identity(owner.id, BATCH)

    # 1. Transient store write "error" on FIRST_SHOWN_VERSION fails closed (HTTP 503).
    async def _error_save(session, envelope, *, expected_generation):
        if envelope.identity == fs_identity:
            return {"status": "error"}
        return await orig_save(session, envelope, expected_generation=expected_generation)

    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", _error_save)
    clock["now"] = T0
    async with _client("o") as c:
        blocked = await c.get(DETAIL)
        assert blocked.status_code == 503
        assert "vault-0" not in blocked.text
    assert state[fs_identity].payload["items"] == {}

    # 2. Read failure on FIRST_SHOWN_VERSION also propagates HTTP 503.
    async def _error_read(session, identity, **kw):
        if identity == fs_identity:
            return EnvelopeRead("unavailable", "durable")
        return await orig_read(session, identity, **kw)

    monkeypatch.setattr(drafts.inbox, "read_snapshot", _error_read)
    async with _client("o") as c:
        assert (await c.get(DETAIL)).status_code == 503
    monkeypatch.setattr(drafts.inbox, "read_snapshot", orig_read)

    # 3. CAS exhaustion across all retries fails closed (HTTP 503).
    attempts = {"n": 0}

    async def _always_miss(session, envelope, *, expected_generation):
        if envelope.identity == fs_identity:
            attempts["n"] += 1
            return {"status": "cas-miss"}
        return await orig_save(session, envelope, expected_generation=expected_generation)

    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", _always_miss)
    async with _client("o") as c:
        exhausted = await c.get(DETAIL)
        assert exhausted.status_code == 503
        assert "vault-0" not in exhausted.text
    assert attempts["n"] == drafts._FIRST_SHOWN_MAX_CAS_RETRIES
    assert state[fs_identity].payload["items"] == {}

    # 4. Restore healthy store, seal live manifest (200), reopen (200), answer both -> verified True.
    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", orig_save)
    clock["now"] = T0 + timedelta(seconds=10)
    async with _client(ADMIN) as c:
        assert (await c.post(SEAL, json=_invented_manifest())).status_code == 200

    clock["now"] = T0 + timedelta(seconds=20)
    async with _client("o") as c:
        assert (await c.get(DETAIL)).status_code == 200

    answered_ts = T0 + timedelta(seconds=60)
    clock["now"] = answered_ts
    async with _client("o") as c:
        for i in range(2):
            assert (
                await c.post(
                    WRITE,
                    json={
                        "batch_id": BATCH,
                        "item_key": f"vault-{i}",
                        "position": i + 1,
                        "answer": "keep",
                    },
                )
            ).status_code == 200
    for row in db.query(RankingGrade).all():
        row.graded_at = answered_ts
    db.commit()

    async with _client(READ) as c:
        exp = await c.get(EXPORT_SEALED)
        assert exp.status_code == 200
        body = exp.json()
        assert body["sealed_manifests"][BATCH]["provenance_verified"] is True
        assert all(r["provenance_verified"] is True for r in body["rows"])


@pytest.mark.asyncio
async def test_first_shown_before_seal_never_verifies_provenance(env):
    db, _state, clock, _owner = env
    pre_batch = "label-drafts-previw16355"
    pre_detail = ROOT + "/batch/" + pre_batch
    pre_seal = ROOT + "/drafts/" + pre_batch + "/seal-manifest"
    pre_export = ROOT + "/answers-export?batch_id=" + pre_batch + "&include_sealed_manifest=true"

    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch(2, batch_id=pre_batch))).status_code == 200

    # First detail succeeds BEFORE manifest is sealed.
    clock["now"] = T0
    async with _client("o") as c:
        assert (await c.get(pre_detail)).status_code == 200

    # Live seal happens AFTER first_shown_at (T0 + 30s > T0).
    clock["now"] = T0 + timedelta(seconds=30)
    async with _client(ADMIN) as c:
        assert (await c.post(pre_seal, json=_invented_manifest())).status_code == 200

    # Reopen and answer both -> provenance_verified must remain False.
    answered_ts = T0 + timedelta(seconds=90)
    clock["now"] = answered_ts
    async with _client("o") as c:
        assert (await c.get(pre_detail)).status_code == 200
        for i in range(2):
            assert (
                await c.post(
                    WRITE,
                    json={
                        "batch_id": pre_batch,
                        "item_key": f"vault-{i}",
                        "position": i + 1,
                        "answer": "keep",
                    },
                )
            ).status_code == 200
    for row in db.query(RankingGrade).filter(RankingGrade.slate_id == pre_batch).all():
        row.graded_at = answered_ts
    db.commit()

    async with _client(READ) as c:
        exp = await c.get(pre_export)
        assert exp.status_code == 200
        body = exp.json()
        assert body["sealed_manifests"][pre_batch]["provenance_verified"] is False
        assert all(r["provenance_verified"] is False for r in body["rows"])


@pytest.mark.asyncio
@pytest.mark.parametrize("pre_upgrade_viewed", [True, False])
async def test_pre_upgrade_batches_never_verify_provenance(env, pre_upgrade_viewed):
    """Pre-upgrade batches lacking FIRST_SHOWN_VERSION never get fabricated first_shown_at."""
    from app.utils.durable_state import DurableEnvelope, generation_for

    db, state, clock, owner = env
    legacy_batch = "label-drafts-legacy-v0" if pre_upgrade_viewed else "label-drafts-legacy-v1"
    legacy_detail = ROOT + "/batch/" + legacy_batch
    legacy_seal = ROOT + "/drafts/" + legacy_batch + "/seal-manifest"
    legacy_export = (
        ROOT + "/answers-export?batch_id=" + legacy_batch + "&include_sealed_manifest=true"
    )
    items = [
        drafts.game._game_card_triage_item(
            item_key=f"vault-{i}",
            source="guess",
            category="culture",
            date_line="",
            prompt_text=f"Will legacy synthetic event {i} happen?",
            sub_text="",
            preview_rows=[],
            footer_note=None,
        )
        for i in range(2)
    ]
    # Write VERSION envelope directly WITHOUT FIRST_SHOWN_VERSION (simulating pre-#16361 import).
    state[drafts._identity(owner.id)] = DurableEnvelope.build(
        identity=drafts._identity(owner.id),
        schema_version=drafts.VERSION,
        source="labeling",
        generation=generation_for(T0 - timedelta(days=2)),
        generated_at=T0 - timedelta(days=2),
        payload={legacy_batch: items},
    )

    # Simulate pre-upgrade detail read (when applicable) with no tracking envelope.
    if pre_upgrade_viewed:
        clock["now"] = T0 - timedelta(days=1)
        async with _client("o") as c:
            assert (await c.get(legacy_detail)).status_code == 200
        assert drafts._first_shown_identity(owner.id, legacy_batch) not in state

    # Post-upgrade: seal live manifest (200), reopen detail (200), answer 1 then both.
    clock["now"] = T0
    async with _client(ADMIN) as c:
        assert (await c.post(legacy_seal, json=_invented_manifest())).status_code == 200

    clock["now"] = T0 + timedelta(seconds=30)
    async with _client("o") as c:
        assert (await c.get(legacy_detail)).status_code == 200
    assert drafts._first_shown_identity(owner.id, legacy_batch) not in state

    answered_ts = T0 + timedelta(seconds=90)
    clock["now"] = answered_ts
    for i in range(2):
        async with _client("o") as c:
            assert (
                await c.post(
                    WRITE,
                    json={
                        "batch_id": legacy_batch,
                        "item_key": f"vault-{i}",
                        "position": i + 1,
                        "answer": "keep",
                    },
                )
            ).status_code == 200
        for row in db.query(RankingGrade).filter(RankingGrade.slate_id == legacy_batch).all():
            row.graded_at = answered_ts
        db.commit()
        async with _client(READ) as c:
            exp = await c.get(legacy_export)
            assert exp.status_code == 200
            body = exp.json()
            assert body["count"] == i + 1
            assert body["sealed_manifests"][legacy_batch]["provenance_verified"] is False
            for r in body["rows"]:
                assert r["first_shown_at"] is None
                assert r["provenance_verified"] is False


@pytest.mark.asyncio
async def test_new_batch_seal_before_import_verifies_provenance_and_init_fails_closed(
    env, monkeypatch
):
    db, state, clock, owner = env
    pre_batch = "label-drafts-new-seal-first"
    pre_seal = ROOT + "/drafts/" + pre_batch + "/seal-manifest"
    pre_detail = ROOT + "/batch/" + pre_batch
    pre_export = ROOT + "/answers-export?batch_id=" + pre_batch + "&include_sealed_manifest=true"

    # Seal before import_batch -> fail closed if FIRST_SHOWN_VERSION init fails.
    clock["now"] = T0
    async with _client(ADMIN) as c:
        assert (await c.post(pre_seal, json=_invented_manifest())).status_code == 200

    orig_save = drafts.inbox.publish_cas_snapshot_in_txn

    async def _fail_fs_init(session, envelope, *, expected_generation):
        if envelope.schema_version == drafts.FIRST_SHOWN_VERSION:
            return {"status": "error"}
        return await orig_save(session, envelope, expected_generation=expected_generation)

    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", _fail_fs_init)
    async with _client(ADMIN) as c:
        bad_import = await c.post(IMPORT, json=_invented_batch(2, batch_id=pre_batch))
        assert bad_import.status_code == 503

    # Restore healthy store: remove uncommitted VERSION write from in-memory fake store.
    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", orig_save)
    state.pop(drafts._identity(owner.id), None)

    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_invented_batch(2, batch_id=pre_batch))).status_code == 200

    clock["now"] = T0 + timedelta(seconds=20)
    async with _client("o") as c:
        assert (await c.get(pre_detail)).status_code == 200

    answered_ts = T0 + timedelta(seconds=80)
    clock["now"] = answered_ts
    async with _client("o") as c:
        for i in range(2):
            assert (
                await c.post(
                    WRITE,
                    json={
                        "batch_id": pre_batch,
                        "item_key": f"vault-{i}",
                        "position": i + 1,
                        "answer": "great",
                    },
                )
            ).status_code == 200
    for row in db.query(RankingGrade).filter(RankingGrade.slate_id == pre_batch).all():
        row.graded_at = answered_ts
    db.commit()

    async with _client(READ) as c:
        exp = await c.get(pre_export)
        assert exp.status_code == 200
        body = exp.json()
        assert body["sealed_manifests"][pre_batch]["provenance_verified"] is True
        assert all(r["provenance_verified"] is True for r in body["rows"])


# ---------------------------------------------------------------------------
# The seal travels with the import, and the Arena keeps the same first-shown time
# ---------------------------------------------------------------------------

WAVE = "label-drafts-w9-combos-seal16355"
WAVE_SEAL = ROOT + "/drafts/" + WAVE + "/seal-manifest"
WAVE_EXPORT = ROOT + "/answers-export?batch_id=" + WAVE + "&include_sealed_manifest=true"
ARENA = "/api/admin/taste-arena"


def _wave_import(**extra) -> dict:
    """A two-card set the Arena can deal as one pair."""
    batch = _invented_batch(2, batch_id=WAVE)
    for draft in batch["drafts"]:
        draft["card"].update(
            layout="binary",
            preview_rows=[{"label": "Yes", "percent": 60}, {"label": "No", "percent": 40}],
        )
    return {**batch, **extra}


def _staged_store(monkeypatch, state: dict, *, fail_on: str | None = None) -> None:
    """Writes land only when the transaction commits, as they do in Postgres."""
    staged: dict = {}

    async def _save(_db, envelope, *, expected_generation):
        if envelope.schema_version == fail_on:
            return {"status": "error"}
        current = state[envelope.identity].generation if envelope.identity in state else None
        if expected_generation != current:
            return {"status": "cas-miss"}
        staged[envelope.identity] = envelope
        return {"status": "ok"}

    async def _commit(_db):
        if fail_on == "commit":
            raise drafts.HTTPException(503, "Could not save.")
        state.update(staged)
        staged.clear()

    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", _save)
    monkeypatch.setattr(drafts.inbox, "commit_answer", _commit)


@pytest.mark.asyncio
async def test_import_saves_the_cards_and_their_seal_together(env, monkeypatch):
    _db, state, clock, owner = env
    _staged_store(monkeypatch, state)
    body = _invented_batch() | {"research": True, "sealed_manifest": _invented_manifest()}
    async with _client(ADMIN) as c:
        res = await c.post(IMPORT, json=body)
        assert res.status_code == 200, res.text
        seal = res.json()["sealed_manifest"]
        assert seal["frozen_at"] == T0.isoformat()
        assert (seal["item_count"], seal["already_sealed"]) == (2, False)

        # The reply was lost and the same import is sent again: nothing changes.
        clock["now"] = T0 + timedelta(minutes=5)
        again = await c.post(IMPORT, json=body)
        assert again.status_code == 200
        assert again.json()["sealed_manifest"] == seal | {"already_sealed": True}

        # The same cards with another seal are refused.
        other = body | {"sealed_manifest": _invented_manifest(arm="arm_changed")}
        assert (await c.post(IMPORT, json=other)).status_code == 409
    stored = state[drafts._sealed_manifest_identity(owner.id, BATCH)].payload
    assert stored["frozen_at"] == T0.isoformat()
    assert BATCH in state[drafts._identity(owner.id)].payload


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fail_on",
    [
        drafts.VERSION,
        drafts.SEALED_MANIFEST_VERSION,
        drafts.FIRST_SHOWN_VERSION,
        "commit",
    ],
)
async def test_a_failed_import_leaves_neither_seal_nor_cards(env, monkeypatch, fail_on):
    _db, state, _clock, _owner = env
    _staged_store(monkeypatch, state, fail_on=fail_on)
    async with _client(ADMIN) as c:
        res = await c.post(
            IMPORT, json=_invented_batch() | {"sealed_manifest": _invented_manifest()}
        )
    assert res.status_code == 503
    assert state == {}


@pytest.mark.asyncio
async def test_a_research_set_without_a_live_seal_is_refused(env):
    _db, state, _clock, _owner = env
    historical = _invented_manifest(
        is_historical_backfill=True, frozen_at="2025-11-01T00:00:00+00:00"
    )
    async with _client(ADMIN) as c:
        bare = await c.post(IMPORT, json=_invented_batch() | {"research": True})
        assert bare.status_code == 422
        assert "sealed" in bare.json()["detail"]

        # An old upload cannot show what was known before the first look.
        carried = _invented_batch() | {"research": True, "sealed_manifest": historical}
        assert (await c.post(IMPORT, json=carried)).status_code == 422

        # Every card needs its own sealed entry.
        partial = _invented_manifest()
        del partial["items"]["vault-1"]
        short = _invented_batch() | {"sealed_manifest": partial}
        assert (await c.post(IMPORT, json=short)).status_code == 422
        assert state == {}

        # A set that is not marked as research imports as it always did.
        plain = await c.post(IMPORT, json=_invented_batch())
        assert plain.json() == {"batch_id": BATCH, "count": 2}
        # Marking it later does not make it sealed.
        assert (
            await c.post(IMPORT, json=_invented_batch() | {"research": True})
        ).status_code == 422
        # A live seal written on its own route counts.
        assert (await c.post(SEAL, json=_invented_manifest())).status_code == 200
        assert (
            await c.post(IMPORT, json=_invented_batch() | {"research": True})
        ).status_code == 200


@pytest.fixture
def arena(env, monkeypatch):
    """The Arena on the same made-up store and clock as the inbox."""
    from app.services import taste_arena_service as svc

    db, state, clock, owner = env

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]

    async def _get(_db, identity, **_kw):
        if identity not in state:
            return EnvelopeRead("missing", "durable")
        return EnvelopeRead("ok", "durable", envelope=state[identity])

    async def _save(_db, envelope, *, expected_generation=None):
        current = state[envelope.identity].generation if envelope.identity in state else None
        if expected_generation != current:
            return {"status": "cas-miss"}
        state[envelope.identity] = envelope
        return {"status": "ok"}

    monkeypatch.setattr(svc, "datetime", _Clock)
    monkeypatch.setattr(svc, "read_snapshot", _get)
    monkeypatch.setattr(svc, "publish_cas_snapshot", _save)
    monkeypatch.setattr(svc, "publish_cas_snapshot_in_txn", _save)
    svc._PENDING_DUELS.clear()
    yield db, state, clock, owner
    svc._PENDING_DUELS.clear()


async def _deal(c: httpx.AsyncClient, key: str) -> httpx.Response:
    return await c.get(f"{ARENA}/next-duel?client_request_id={key}")


async def _answer(c: httpx.AsyncClient, duel: dict, verdict: str) -> httpx.Response:
    return await c.post(
        f"{ARENA}/turn",
        json={
            "duel_id": duel["duel_id"],
            "card_a_id": duel["card_a"]["id"],
            "card_b_id": duel["card_b"]["id"],
            "guess_a": 50,
            "guess_b": 50,
            "verdict": verdict,
            "play_ms": 1500,
            "enable_llm_quip": False,
        },
    )


@pytest.mark.asyncio
async def test_export_shows_sealed_then_first_shown_then_first_answer(arena):
    _db, state, clock, owner = arena
    async with _client(ADMIN) as c:
        body = _wave_import(research=True, sealed_manifest=_invented_manifest())
        assert (await c.post(IMPORT, json=body)).status_code == 200

    shown = T0 + timedelta(seconds=30)
    clock["now"] = shown
    async with _client("o") as c:
        first = await _deal(c, "first-load")
        assert first.status_code == 200, first.text
        assert first.json()["deck"]["mode"] == "staged_wave"
        assert "first_shown" not in first.text and "frozen" not in first.text

        # The reply was lost. The same pair comes back and keeps its first time.
        clock["now"] = T0 + timedelta(seconds=90)
        again = await _deal(c, "first-load")
        assert again.json() == first.json()
        stamped = state[drafts._first_shown_identity(owner.id, WAVE)].payload["items"]
        assert stamped == {"vault-0": shown.isoformat(), "vault-1": shown.isoformat()}

        answered = T0 + timedelta(seconds=120)
        clock["now"] = answered
        assert (await _answer(c, first.json(), "a_better")).status_code == 200
        # A change of mind moves the last answer and never the first one.
        revised = T0 + timedelta(seconds=200)
        clock["now"] = revised
        assert (await _answer(c, first.json(), "b_better")).status_code == 200

    async with _client(READ) as c:
        out = (await c.get(WAVE_EXPORT)).json()
    seal = out["sealed_manifests"][WAVE]
    assert (out["count"], out["arena_count"]) == (0, 2)
    assert {row["item_key"] for row in out["arena_rows"]} == {"vault-0", "vault-1"}
    for row in out["arena_rows"]:
        assert seal["frozen_at"] == T0.isoformat()
        assert row["first_shown_at"] == shown.isoformat()
        assert row["first_answered_at"] == answered.isoformat()
        assert row["answered_at"] == revised.isoformat()
        assert row["verdict"] == "b_better"
        assert row["provenance_verified"] is True
        assert "user_id" not in row
    assert seal["provenance_verified"] is True


@pytest.mark.asyncio
async def test_a_set_cannot_be_sealed_after_an_arena_answer(arena):
    _db, _state, clock, _owner = arena
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=_wave_import())).status_code == 200
    clock["now"] = T0 + timedelta(seconds=30)
    async with _client("o") as c:
        duel = (await _deal(c, "k1")).json()
        assert (await _answer(c, duel, "a_better")).status_code == 200
    async with _client(ADMIN) as c:
        assert (await c.post(WAVE_SEAL, json=_invented_manifest())).status_code == 409


@pytest.mark.asyncio
async def test_a_pair_is_not_sent_until_its_first_shown_time_is_saved(arena, monkeypatch):
    _db, state, clock, owner = arena
    async with _client(ADMIN) as c:
        body = _wave_import(sealed_manifest=_invented_manifest())
        assert (await c.post(IMPORT, json=body)).status_code == 200

    clock["now"] = T0 + timedelta(seconds=30)
    good_save = drafts.inbox.publish_cas_snapshot_in_txn

    async def _broken(_db, _envelope, *, expected_generation):
        return {"status": "error"}

    monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", _broken)
    async with _client("o") as c:
        refused = await _deal(c, "first-load")
        assert refused.status_code == 503
        assert "vault" not in refused.text and "harbor" not in refused.text

        # The store is back. The same key brings the same saved pair, now stamped.
        monkeypatch.setattr(drafts.inbox, "publish_cas_snapshot_in_txn", good_save)
        clock["now"] = T0 + timedelta(seconds=60)
        pair = await _deal(c, "first-load")
        assert pair.status_code == 200
        assert pair.json()["deck"]["mode"] == "staged_wave"
    stamped = state[drafts._first_shown_identity(owner.id, WAVE)].payload["items"]
    assert set(stamped.values()) == {(T0 + timedelta(seconds=60)).isoformat()}

    clock["now"] = T0 + timedelta(seconds=90)
    async with _client("o") as c:
        assert (await _answer(c, pair.json(), "a_better")).status_code == 200
    # The refused reply never left, so the second one really was the first look.
    async with _client(READ) as c:
        out = (await c.get(WAVE_EXPORT)).json()
    assert [row["provenance_verified"] for row in out["arena_rows"]] == [True, True]


# ---------------------------------------------------------------------------
# Sets the Arena may have shown before it kept first looks
# ---------------------------------------------------------------------------


def _wave_of(n: int) -> tuple[dict, dict]:
    """A set of ``n`` cards the Arena can deal, and a live seal for it."""
    batch = _invented_batch(n, batch_id=WAVE)
    for draft in batch["drafts"]:
        draft["card"].update(
            layout="binary",
            preview_rows=[{"label": "Yes", "percent": 60}, {"label": "No", "percent": 40}],
        )
    entry = _invented_manifest()["items"]["vault-0"]
    keys = [draft["draft_id"] for draft in batch["drafts"]]
    seal = _invented_manifest() | {"items": {k: entry | {"item_key": k} for k in keys}}
    return batch, seal


def _change(state: dict, identity: str, change) -> None:
    """Rewrite one stored record in place."""
    from app.utils.durable_state import DurableEnvelope

    old = state[identity]
    payload = deepcopy(old.payload)
    change(payload)
    state[identity] = DurableEnvelope.build(
        identity=identity,
        schema_version=old.schema_version,
        source=old.source,
        generation=old.generation,
        generated_at=old.generated_at,
        payload=payload,
    )


async def _import_before_the_upgrade(state: dict, owner, batch: dict) -> None:
    """The set as it was stored while the Arena kept no first looks."""
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=batch)).status_code == 200
    identity = drafts._first_shown_identity(owner.id, WAVE)
    _change(state, identity, lambda p: p.pop("arena_tracked_from_import"))
    assert set(state[identity].payload) == {"batch_id", "tracked_from_import", "items"}


async def _deal_before_the_upgrade(monkeypatch, state: dict, owner, key: str) -> dict:
    """An Arena pair as the earlier code dealt it: listed as offered, with no time kept."""
    from app.services import taste_arena_service as svc

    with monkeypatch.context() as m:
        m.setattr(svc, "_record_offer_first_shown", AsyncMock())
        async with _client("o") as c:
            pair = (await _deal(c, key)).json()
    assert pair["deck"]["mode"] == "staged_wave"

    def _unmark(profile: dict) -> None:
        for offer in profile["served_duels"].values():
            offer.pop("first_shown_kept")

    _change(state, svc.profile_identity(owner.id), _unmark)
    return pair


def _keys_in(state: dict, owner, pair: dict) -> set[str]:
    from app.services import taste_arena_service as svc

    offer = state[svc.profile_identity(owner.id)].payload["served_duels"][pair["duel_id"]]
    return {offer["card_a"]["draft_item_key"], offer["card_b"]["draft_item_key"]}


async def _seal_by(path: str, batch: dict, seal: dict) -> None:
    async with _client(ADMIN) as c:
        if path == "import":
            body = batch | {"research": True, "sealed_manifest": seal}
            res = await c.post(IMPORT, json=body)
        else:
            res = await c.post(WAVE_SEAL, json=seal)
    assert res.status_code == 200, res.text


async def _answer_in_inbox(db, clock, keys: list[str], at: datetime) -> None:
    clock["now"] = at
    async with _client("o") as c:
        for key in keys:
            body = {
                "batch_id": WAVE,
                "item_key": key,
                "position": int(key.removeprefix("vault-")) + 1,
                "answer": "keep",
            }
            assert (await c.post(WRITE, json=body)).status_code == 200
    for row in db.query(RankingGrade).filter(RankingGrade.surface == drafts.SURFACE):
        row.graded_at = at
    db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["import", "route"])
@pytest.mark.parametrize("sealed_first", [False, True])
async def test_a_card_the_arena_showed_untimed_is_never_a_proven_first_look(
    arena, monkeypatch, path, sealed_first
):
    """Two of four cards were on an Arena screen before first looks were kept there."""
    db, state, clock, owner = arena
    batch, seal = _wave_of(4)
    await _import_before_the_upgrade(state, owner, batch)
    if sealed_first:
        clock["now"] = T0 + timedelta(seconds=5)
        await _seal_by(path, batch, seal)
    clock["now"] = T0 + timedelta(seconds=10)
    pair = await _deal_before_the_upgrade(monkeypatch, state, owner, "before")
    seen = _keys_in(state, owner, pair)
    assert len(seen) == 2
    if not sealed_first:
        clock["now"] = T0 + timedelta(seconds=20)
        await _seal_by(path, batch, seal)

    # The inbox opens all four cards and all four are answered there.
    opened = T0 + timedelta(seconds=30)
    clock["now"] = opened
    async with _client("o") as c:
        assert (await c.get(ROOT + "/batch/" + WAVE)).status_code == 200
    every = [draft["draft_id"] for draft in batch["drafts"]]
    await _answer_in_inbox(db, clock, every, T0 + timedelta(seconds=40))

    async with _client(READ) as c:
        out = (await c.get(WAVE_EXPORT)).json()
        plain = (await c.get(WAVE_EXPORT.replace("&include_sealed_manifest=true", ""))).json()
    assert out["count"] == 4
    for row in out["rows"]:
        never_shown_before = row["item_key"] not in seen
        assert row["provenance_verified"] is never_shown_before
        assert row["first_shown_at"] == (opened.isoformat() if never_shown_before else None)
    assert out["sealed_manifests"][WAVE]["provenance_verified"] is False
    assert [r["first_shown_at"] for r in plain["rows"]] == [
        r["first_shown_at"] for r in out["rows"]
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["import", "route"])
@pytest.mark.parametrize("place", ["inbox", "arena"])
async def test_an_older_set_nobody_saw_still_proves_its_first_look(arena, path, place):
    db, state, clock, owner = arena
    batch, seal = _wave_of(2)
    await _import_before_the_upgrade(state, owner, batch)
    clock["now"] = T0 + timedelta(seconds=20)
    await _seal_by(path, batch, seal)

    opened = T0 + timedelta(seconds=30)
    clock["now"] = opened
    async with _client("o") as c:
        if place == "inbox":
            assert (await c.get(ROOT + "/batch/" + WAVE)).status_code == 200
            await _answer_in_inbox(db, clock, ["vault-0", "vault-1"], T0 + timedelta(seconds=40))
        else:
            pair = (await _deal(c, "after")).json()
            clock["now"] = T0 + timedelta(seconds=40)
            assert (await _answer(c, pair, "a_better")).status_code == 200

    async with _client(READ) as c:
        out = (await c.get(WAVE_EXPORT)).json()
    rows = [*out["rows"], *out["arena_rows"]]
    assert [(r["first_shown_at"], r["provenance_verified"]) for r in rows] == [
        (opened.isoformat(), True)
    ] * 2
    assert out["sealed_manifests"][WAVE]["provenance_verified"] is True


@pytest.mark.asyncio
async def test_an_untimed_pair_brought_back_is_not_its_first_look(arena, monkeypatch):
    """Next was asked again with the same key after the upgrade."""
    _db, state, clock, owner = arena
    batch, seal = _wave_of(2)
    await _import_before_the_upgrade(state, owner, batch)
    clock["now"] = T0 + timedelta(seconds=10)
    before = await _deal_before_the_upgrade(monkeypatch, state, owner, "same-key")
    clock["now"] = T0 + timedelta(seconds=20)
    await _seal_by("import", batch, seal)

    clock["now"] = T0 + timedelta(seconds=30)
    async with _client("o") as c:
        back = (await _deal(c, "same-key")).json()
        assert back["duel_id"] == before["duel_id"]
        clock["now"] = T0 + timedelta(seconds=40)
        assert (await _answer(c, back, "a_better")).status_code == 200
    assert state[drafts._first_shown_identity(owner.id, WAVE)].payload["items"] == {}

    async with _client(READ) as c:
        out = (await c.get(WAVE_EXPORT)).json()
    assert [(r["first_shown_at"], r["provenance_verified"]) for r in out["arena_rows"]] == [
        (None, False)
    ] * 2
    assert out["sealed_manifests"][WAVE]["provenance_verified"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("older_set", [True, False])
async def test_a_full_offer_list_proves_nothing_about_an_older_set(arena, older_set):
    """The list keeps the latest cards only, so an old deal may have dropped off it."""
    from app.services import taste_arena_service as svc
    from app.utils.durable_state import DurableEnvelope

    db, state, clock, owner = arena
    batch, seal = _wave_of(2)
    if older_set:
        await _import_before_the_upgrade(state, owner, batch)
    else:
        async with _client(ADMIN) as c:
            assert (await c.post(IMPORT, json=batch)).status_code == 200
    others = [f"label-drafts-w8-combos-other:o-{i}" for i in range(svc._MAX_OFFERED_DRAFT_KEYS)]
    state[svc.profile_identity(owner.id)] = DurableEnvelope.build(
        identity=svc.profile_identity(owner.id),
        schema_version=svc.PROFILE_SCHEMA_VERSION,
        source="taste_arena",
        payload=svc._default_profile() | {"offered_draft_keys": others},
    )
    clock["now"] = T0 + timedelta(seconds=20)
    await _seal_by("route", batch, seal)
    clock["now"] = T0 + timedelta(seconds=30)
    async with _client("o") as c:
        assert (await c.get(ROOT + "/batch/" + WAVE)).status_code == 200
    await _answer_in_inbox(db, clock, ["vault-0", "vault-1"], T0 + timedelta(seconds=40))

    async with _client(READ) as c:
        out = (await c.get(WAVE_EXPORT)).json()
    assert [r["provenance_verified"] for r in out["rows"]] == [not older_set] * 2


@pytest.mark.asyncio
async def test_an_unreadable_arena_history_stops_the_export(arena, monkeypatch):
    from app.services import taste_arena_service as svc

    _db, _state, _clock, owner = arena
    batch, _seal = _wave_of(2)
    async with _client(ADMIN) as c:
        assert (await c.post(IMPORT, json=batch)).status_code == 200
    good_read = drafts.inbox.read_snapshot

    async def _broken(session, identity, **kw):
        if identity == svc.profile_identity(owner.id):
            return EnvelopeRead("unavailable", "durable")
        return await good_read(session, identity, **kw)

    monkeypatch.setattr(drafts.inbox, "read_snapshot", _broken)
    async with _client(READ) as c:
        assert (await c.get(WAVE_EXPORT)).status_code == 503
