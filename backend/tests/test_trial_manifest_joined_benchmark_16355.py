"""#16355 Slice 3: joined benchmark audit, #16490 Arena guard, provenance & offline CLI.

Uses invented names and historical 2024 timestamps (wall-clock safe under #12252).
Tests all five deterministic classifications, unanswered pre-seal Arena offer
contamination (#16490), historical backfill separation, incomplete-trial sealed
withholding (including readonly-token 403), zero grader PII, auth, and offline
CLI verification.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"

from app.main import app
from app.models.models import (
    DurableStateSnapshot,
    RankingGrade,
    ResearchTrialManifest,
)
from app.routes import admin_utils
from app.services import get_db
from app.services.trial_manifests import audit_trial_manifest_benchmark
from app.utils.trial_manifest_contract import (
    BENCHMARK_AUDIT_SCHEMA_VERSION,
    PROVENANCE_HISTORICAL,
    PROVENANCE_LIVE,
    anonymize_grader_id,
    classify_benchmark_item,
    validate_trial_manifest_input,
)
from app.utils.trial_manifest_verifier import (
    EXIT_COVERAGE_ERROR,
    EXIT_MALFORMED,
    EXIT_OK,
    EXIT_TEMPORAL_ERROR,
    verify_joined_benchmark_bundle,
    verify_manifest_bundle,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
CLI_PATH = BACKEND_DIR / "scripts" / "evals" / "verify_trial_manifest.py"

ADMIN_KEY = "-".join(["admin", "key", "for", "16355", "slice3"])
READONLY_KEY = "-".join(["readonly", "token", "for", "16355", "slice3", "joined", "audit"])
assert len(READONLY_KEY) >= admin_utils.READONLY_TOKEN_MIN_LENGTH

SEAL_TS = datetime(2024, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
SEALED_SECRET = "SEALED_ARM_GAMMA_9921"
GRADER_EMAIL = "private-grader@example.com"


class _AsyncAdapter:
    """Thin async shim around a sync SQLAlchemy SQLite Session."""

    def __init__(self, session: Session):
        self._s = session

    async def execute(self, stmt, params=None):
        return self._s.execute(stmt, params or {})


def _make_sqlite_session() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    ResearchTrialManifest.__table__.create(engine)
    RankingGrade.__table__.create(engine)
    DurableStateSnapshot.__table__.create(engine)
    return Session(engine), engine


def _seed_manifest(
    session: Session,
    *,
    row_id: int = 1,
    trial_key: str,
    batch_id: str,
    item_keys: list[str],
    is_historical_backfill: bool = False,
    historical_frozen_at: datetime | None = None,
) -> ResearchTrialManifest:
    sealed_payload = {
        "items": {
            k: {"item_key": k, "arm": SEALED_SECRET, "score": 0.75}
            for k in item_keys
        }
    }
    validated = validate_trial_manifest_input(
        trial_key=trial_key,
        batch_id=batch_id,
        snapshot_id="snap-2024-06",
        item_count=len(item_keys),
        sealed_payload=sealed_payload,
        public_metadata={"wave": 3, "surface": "mixed"},
        is_historical_backfill=is_historical_backfill,
        historical_frozen_at=historical_frozen_at,
        created_by="unit_test",
    )
    row = ResearchTrialManifest(
        id=row_id,
        trial_key=validated.trial_key,
        batch_id=validated.batch_id,
        snapshot_id=validated.snapshot_id,
        schema_version=validated.schema_version,
        manifest_sha256=validated.manifest_sha256,
        item_count=validated.item_count,
        is_historical_backfill=validated.is_historical_backfill,
        public_metadata=validated.public_metadata,
        sealed_payload=validated.sealed_payload,
        frozen_at=SEAL_TS,
        historical_frozen_at=validated.historical_frozen_at,
        created_by=validated.created_by,
    )
    session.add(row)
    session.commit()
    return row


def _add_snapshot(session: Session, identity: str, schema: str, payload: dict) -> None:
    session.add(
        DurableStateSnapshot(
            identity=identity,
            schema_version=schema,
            generation=1,
            generated_at=SEAL_TS + timedelta(hours=1),
            payload=payload,
            checksum="0" * 64,
            complete=True,
            source="unit_test",
        )
    )


def test_classify_benchmark_item_all_five_and_16490_order():
    t_before = SEAL_TS - timedelta(minutes=10)
    t_shown = SEAL_TS + timedelta(minutes=10)
    t_answer = SEAL_TS + timedelta(minutes=20)

    assert (
        classify_benchmark_item(
            is_historical_backfill=True,
            sealed_at=SEAL_TS,
            earliest_first_shown_at=t_shown,
            answered_at=t_answer,
        )
        == "historical_backfill"
    )
    # #16490: unanswered Arena offer dealt before seal MUST contaminate immediately.
    assert (
        classify_benchmark_item(
            is_historical_backfill=False,
            sealed_at=SEAL_TS,
            earliest_first_shown_at=t_before,
            answered_at=None,
        )
        == "pre_seal_contaminated"
    )
    # Unanswered with post-seal exposure (or none) stays pending.
    assert (
        classify_benchmark_item(
            is_historical_backfill=False,
            sealed_at=SEAL_TS,
            earliest_first_shown_at=t_shown,
            answered_at=None,
        )
        == "pending_unanswered"
    )
    # Missing first_shown or untracked Arena deal cannot earn blind credit.
    assert (
        classify_benchmark_item(
            is_historical_backfill=False,
            sealed_at=SEAL_TS,
            earliest_first_shown_at=None,
            answered_at=t_answer,
        )
        == "unverified_missing_first_shown"
    )
    assert (
        classify_benchmark_item(
            is_historical_backfill=False,
            sealed_at=SEAL_TS,
            earliest_first_shown_at=t_shown,
            answered_at=t_answer,
            untracked_arena_deal=True,
        )
        == "unverified_missing_first_shown"
    )
    assert (
        classify_benchmark_item(
            is_historical_backfill=False,
            sealed_at=SEAL_TS,
            earliest_first_shown_at=t_shown,
            answered_at=t_answer,
        )
        == "blind_verified"
    )


@pytest.mark.asyncio
async def test_audit_joined_benchmark_classic_arena_16490_and_zero_pii():
    s, _eng = _make_sqlite_session()
    try:
        keys = ["k-blind", "k-arena-pre", "k-arena-later", "k-missing-fs", "k-untracked", "k-pending"]
        _seed_manifest(s, trial_key="rtm-live-mix", batch_id="batch-mix", item_keys=keys)

        # Classic grade for k-blind (valid post-seal first_shown <= answered_at, matching user:77).
        s.add(
            RankingGrade(
                id=1,
                slate_id="batch-mix",
                surface="label_private_draft",
                grader="user:77",
                expert=True,
                position=1,
                item_key="k-blind",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(minutes=30),
                served_card_json={"first_answered_at": (SEAL_TS + timedelta(minutes=25)).isoformat()},
            )
        )
        # Classic grade for k-arena-later: answered AFTER seal, but Arena dealt it BEFORE seal (#16490).
        s.add(
            RankingGrade(
                id=2,
                slate_id="batch-mix",
                surface="label_private_draft",
                grader="user:77",
                expert=True,
                position=2,
                item_key="k-arena-later",
                grade="shareable",
                graded_at=SEAL_TS + timedelta(hours=2),
            )
        )
        # Arena grade for k-missing-fs (no first_shown anywhere).
        s.add(
            RankingGrade(
                id=3,
                slate_id="duel-1",
                surface="taste_arena_duel",
                grader="user:77",
                expert=True,
                position=1,
                item_key="duel-1",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(hours=3),
                served_card_json={
                    "draft_batch_a": "batch-mix",
                    "draft_key_a": "k-missing-fs",
                    "first_answered_at": (SEAL_TS + timedelta(hours=3)).isoformat(),
                    "user_id": 77,
                },
            )
        )
        # Classic grade for k-untracked: has Classic first_shown post-seal, but Arena dealt it without timestamp.
        s.add(
            RankingGrade(
                id=4,
                slate_id="batch-mix",
                surface="label_private_draft",
                grader="user:77",
                expert=True,
                position=3,
                item_key="k-untracked",
                grade="neither",
                graded_at=SEAL_TS + timedelta(hours=4),
            )
        )
        _add_snapshot(
            s,
            "label-drafts-first-shown:77:batch-mix",
            "private-drafts-first-shown/v1",
            {
                "tracked_from_import": True,
                "arena_tracked_from_import": False,
                "items": {
                    "k-blind": (SEAL_TS + timedelta(minutes=10)).isoformat(),
                    "k-untracked": (SEAL_TS + timedelta(minutes=15)).isoformat(),
                    "k-pending": (SEAL_TS + timedelta(minutes=20)).isoformat(),
                },
            },
        )
        # Arena profile contains:
        # 1) unanswered offer for k-arena-pre dealt BEFORE seal (#16490)
        # 2) offer for k-arena-later dealt BEFORE seal even though answered later in Classic
        # 3) offered_draft_keys entry for k-untracked with NO timestamp
        _add_snapshot(
            s,
            "taste-arena-profile:77",
            "taste-arena-profile/v1",
            {
                "offered_draft_keys": ["batch-mix:k-untracked"],
                "served_duels": {
                    "d-pre": {
                        "offered_at": (SEAL_TS - timedelta(minutes=5)).isoformat(),
                        "card_a": {"draft_batch_id": "batch-mix", "draft_item_key": "k-arena-pre"},
                        "card_b": {"draft_batch_id": "batch-mix", "draft_item_key": "k-arena-later"},
                    }
                },
            },
        )
        s.commit()

        audit = await audit_trial_manifest_benchmark(
            _AsyncAdapter(s),
            "rtm-live-mix",
            include_sealed_items=False,
            allow_incomplete_sealed=False,
        )
        assert audit["schema_version"] == BENCHMARK_AUDIT_SCHEMA_VERSION
        assert audit["provenance_mode"] == PROVENANCE_LIVE
        assert audit["complete"] is False
        assert audit["sealed_forecasts_withheld"] is True
        assert audit["blind_credit_eligible"] == 1
        assert audit["counts"] == {
            "blind_verified": 1,
            "pre_seal_contaminated": 2,
            "unverified_missing_first_shown": 2,
            "historical_backfill": 0,
            "pending_unanswered": 1,
        }
        assert audit["items"]["k-blind"]["status"] == "blind_verified"
        assert audit["items"]["k-arena-pre"]["status"] == "pre_seal_contaminated"
        assert audit["items"]["k-arena-later"]["status"] == "pre_seal_contaminated"
        assert audit["items"]["k-missing-fs"]["status"] == "unverified_missing_first_shown"
        assert audit["items"]["k-untracked"]["status"] == "unverified_missing_first_shown"
        assert audit["items"]["k-pending"]["status"] == "pending_unanswered"

        # Zero sealed forecasts and zero raw grader PII.
        rendered = json.dumps(audit)
        assert SEALED_SECRET not in rendered
        assert GRADER_EMAIL not in rendered
        assert "user:77" not in rendered
        assert anonymize_grader_id("rtm-live-mix", "user:77") in audit["items"]["k-blind"]["anonymized_grader_hashes"]

        # Incomplete trial refuses sealed items for read-only callers, allows full admin.
        with pytest.raises(PermissionError):
            await audit_trial_manifest_benchmark(
                _AsyncAdapter(s),
                "rtm-live-mix",
                include_sealed_items=True,
                allow_incomplete_sealed=False,
            )
        admin_audit = await audit_trial_manifest_benchmark(
            _AsyncAdapter(s),
            "rtm-live-mix",
            include_sealed_items=True,
            allow_incomplete_sealed=True,
        )
        assert admin_audit["sealed_forecasts_withheld"] is False
        assert admin_audit["items"]["k-blind"]["sealed_item"]["arm"] == SEALED_SECRET

        # Offline verifier passes and prints aggregate counts ONLY.
        report = verify_manifest_bundle(audit)
        assert report.ok is True
        assert report.exit_code == EXIT_OK
        proc = subprocess.run(
            [sys.executable, str(CLI_PATH), "--input", "-"],
            input=json.dumps(audit),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == EXIT_OK, proc.stderr
        cli_out = json.loads(proc.stdout)
        assert cli_out["counts"] == audit["counts"]
        assert SEALED_SECRET not in proc.stdout
        assert GRADER_EMAIL not in proc.stdout

        # Tampered classification -> EXIT_TEMPORAL_ERROR.
        tampered = json.loads(json.dumps(audit))
        tampered["items"]["k-arena-pre"]["status"] = "blind_verified"
        assert verify_manifest_bundle(tampered).exit_code == EXIT_TEMPORAL_ERROR

        # Tampered aggregate counts -> EXIT_COVERAGE_ERROR.
        bad_counts = json.loads(json.dumps(audit))
        bad_counts["counts"]["blind_verified"] = 99
        assert verify_manifest_bundle(bad_counts).exit_code == EXIT_COVERAGE_ERROR

        # Tampered complete flag -> EXIT_COVERAGE_ERROR.
        bad_complete = json.loads(json.dumps(audit))
        bad_complete["complete"] = True
        assert verify_manifest_bundle(bad_complete).exit_code == EXIT_COVERAGE_ERROR

        # Injected raw PII key -> EXIT_MALFORMED.
        with_pii = json.loads(json.dumps(audit))
        with_pii["items"]["k-blind"]["email"] = GRADER_EMAIL
        assert verify_manifest_bundle(with_pii).exit_code == EXIT_MALFORMED
    finally:
        s.close()


@pytest.mark.asyncio
async def test_historical_backfill_never_earns_blind_credit():
    s, _eng = _make_sqlite_session()
    try:
        _seed_manifest(
            s,
            trial_key="rtm-hist-only",
            batch_id="batch-hist",
            item_keys=["h-1"],
            is_historical_backfill=True,
            historical_frozen_at=SEAL_TS - timedelta(days=2),
        )
        audit = await audit_trial_manifest_benchmark(_AsyncAdapter(s), "rtm-hist-only")
        assert audit["provenance_mode"] == PROVENANCE_HISTORICAL
        assert audit["complete"] is False
        assert audit["blind_credit_eligible"] == 0
        assert audit["counts"]["historical_backfill"] == 1
        assert audit["counts"]["blind_verified"] == 0
        assert verify_manifest_bundle(audit).exit_code == EXIT_OK
        assert verify_manifest_bundle(audit, require_live_provenance=True).exit_code == EXIT_TEMPORAL_ERROR
        with pytest.raises(PermissionError):
            await audit_trial_manifest_benchmark(
                _AsyncAdapter(s),
                "rtm-hist-only",
                include_sealed_items=True,
                allow_incomplete_sealed=False,
            )
    finally:
        s.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("offset_seconds", [-1, 0])
async def test_unanswered_pre_seal_arena_view_stays_incomplete_and_withheld(
    monkeypatch, offset_seconds
):
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_KEY)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_KEY)
    s, _eng = _make_sqlite_session()
    try:
        _seed_manifest(
            s,
            trial_key="rtm-unans-contam",
            batch_id="batch-unans",
            item_keys=["u-1"],
        )
        _add_snapshot(
            s,
            "taste-arena-profile:101",
            "taste-arena-profile/v1",
            {
                "served_duels": {
                    "d-1": {
                        "offered_at": (SEAL_TS + timedelta(seconds=offset_seconds)).isoformat(),
                        "card_a": {"draft_batch_id": "batch-unans", "draft_item_key": "u-1"},
                    }
                }
            },
        )
        s.commit()

        app.dependency_overrides[get_db] = lambda: _AsyncAdapter(s)
        client = TestClient(app)
        url = "/api/admin/ranking/evals/manifests/rtm-unans-contam/benchmark"

        r_default = client.get(url, headers={"Authorization": f"Bearer {READONLY_KEY}"})
        assert r_default.status_code == 200
        body = r_default.json()
        assert body["items"]["u-1"]["status"] == "pre_seal_contaminated"
        assert body["complete"] is False
        assert body["sealed_forecasts_withheld"] is True
        assert SEALED_SECRET not in json.dumps(body)
        assert verify_manifest_bundle(body).exit_code == EXIT_OK

        r_ro_sealed = client.get(
            url + "?include_sealed_items=true",
            headers={"Authorization": f"Bearer {READONLY_KEY}"},
        )
        assert r_ro_sealed.status_code == 403
        assert SEALED_SECRET not in r_ro_sealed.text

        r_adm_sealed = client.get(
            url + "?include_sealed_items=true",
            headers={"Authorization": f"Bearer {ADMIN_KEY}"},
        )
        assert r_adm_sealed.status_code == 200
        assert r_adm_sealed.json()["items"]["u-1"]["sealed_item"]["arm"] == SEALED_SECRET
    finally:
        app.dependency_overrides.clear()
        s.close()


@pytest.mark.asyncio
async def test_cross_grader_pooling_and_full_arena_history_earn_zero_blind_credit():
    s, _eng = _make_sqlite_session()
    try:
        _seed_manifest(
            s,
            trial_key="rtm-grader-iso",
            batch_id="batch-iso",
            item_keys=["x-cross", "x-full-hist"],
        )
        # x-cross: Grader A (user:11) viewed at +1s, Grader B (user:22) answered at +2s.
        _add_snapshot(
            s,
            "label-drafts-first-shown:11:batch-iso",
            "private-drafts-first-shown/v1",
            {
                "tracked_from_import": True,
                "arena_tracked_from_import": True,
                "items": {"x-cross": (SEAL_TS + timedelta(seconds=1)).isoformat()},
            },
        )
        s.add(
            RankingGrade(
                id=10,
                slate_id="batch-iso",
                surface="label_private_draft",
                grader="user:22",
                expert=True,
                position=1,
                item_key="x-cross",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=2),
            )
        )
        # x-full-hist: Classic timeline for user:33 with arena_tracked_from_import=False
        # and a full 2,000-entry Arena offer history (history_whole=False).
        _add_snapshot(
            s,
            "label-drafts-first-shown:33:batch-iso",
            "private-drafts-first-shown/v1",
            {
                "tracked_from_import": True,
                "arena_tracked_from_import": False,
                "items": {"x-full-hist": (SEAL_TS + timedelta(seconds=1)).isoformat()},
            },
        )
        _add_snapshot(
            s,
            "taste-arena-profile:33",
            "taste-arena-profile/v1",
            {
                "offered_draft_keys": [f"other-batch:item-{i}" for i in range(2000)],
                "served_duels": {},
            },
        )
        s.add(
            RankingGrade(
                id=11,
                slate_id="batch-iso",
                surface="label_private_draft",
                grader="user:33",
                expert=True,
                position=2,
                item_key="x-full-hist",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=5),
            )
        )
        s.commit()

        audit = await audit_trial_manifest_benchmark(_AsyncAdapter(s), "rtm-grader-iso")
        assert audit["complete"] is True
        assert audit["blind_credit_eligible"] == 0
        assert audit["counts"]["unverified_missing_first_shown"] == 2
        assert audit["items"]["x-cross"]["status"] == "unverified_missing_first_shown"
        assert audit["items"]["x-cross"]["grader_timeline_verified"] is False
        assert audit["items"]["x-full-hist"]["status"] == "unverified_missing_first_shown"
        assert audit["items"]["x-full-hist"]["untracked_arena_deal"] is True
        assert verify_manifest_bundle(audit).exit_code == EXIT_OK
    finally:
        s.close()


def test_benchmark_route_real_service_auth_and_withholding(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_KEY)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_KEY)
    s, _eng = _make_sqlite_session()
    try:
        _seed_manifest(
            s,
            trial_key="rtm-route-real",
            batch_id="batch-route",
            item_keys=["r-blind", "r-pending"],
        )
        _add_snapshot(
            s,
            "label-drafts-first-shown:55:batch-route",
            "private-drafts-first-shown/v1",
            {
                "tracked_from_import": True,
                "arena_tracked_from_import": True,
                "items": {"r-blind": (SEAL_TS + timedelta(seconds=5)).isoformat()},
            },
        )
        s.add(
            RankingGrade(
                id=21,
                slate_id="batch-route",
                surface="label_private_draft",
                grader="user:55",
                expert=True,
                position=1,
                item_key="r-blind",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=10),
            )
        )
        s.commit()

        app.dependency_overrides[get_db] = lambda: _AsyncAdapter(s)
        client = TestClient(app)
        url = "/api/admin/ranking/evals/manifests/rtm-route-real/benchmark"

        # Anonymous rejected 403.
        assert client.get(url).status_code == 403
        # Readonly token allowed for unsealed benchmark audit.
        r_ro = client.get(url, headers={"Authorization": f"Bearer {READONLY_KEY}"})
        assert r_ro.status_code == 200
        assert r_ro.headers["cache-control"] == "private, no-store"
        ro_body = r_ro.json()
        assert ro_body["sealed_forecasts_withheld"] is True
        assert ro_body["complete"] is False
        assert ro_body["blind_credit_eligible"] == 1
        assert SEALED_SECRET not in json.dumps(ro_body)
        assert "user:55" not in json.dumps(ro_body)
        # Readonly token rejected 403 when asking for sealed items on incomplete trial.
        r_ro_sealed = client.get(
            url + "?include_sealed_items=true",
            headers={"Authorization": f"Bearer {READONLY_KEY}"},
        )
        assert r_ro_sealed.status_code == 403
        # Full ADMIN_TOKEN allowed even while incomplete.
        r_adm = client.get(
            url + "?include_sealed_items=true",
            headers={"Authorization": f"Bearer {ADMIN_KEY}"},
        )
        assert r_adm.status_code == 200
        assert r_adm.json()["sealed_forecasts_withheld"] is False
        assert r_adm.json()["items"]["r-blind"]["sealed_item"]["arm"] == SEALED_SECRET

        # Once all items are answered, readonly token MAY read sealed items.
        s.add(
            RankingGrade(
                id=22,
                slate_id="batch-route",
                surface="label_private_draft",
                grader="user:55",
                expert=True,
                position=2,
                item_key="r-pending",
                grade="neither",
                graded_at=SEAL_TS + timedelta(seconds=20),
            )
        )
        s.commit()
        r_ro_complete = client.get(
            url + "?include_sealed_items=true",
            headers={"Authorization": f"Bearer {READONLY_KEY}"},
        )
        assert r_ro_complete.status_code == 200
        assert r_ro_complete.json()["complete"] is True
        assert r_ro_complete.json()["sealed_forecasts_withheld"] is False
    finally:
        app.dependency_overrides.clear()
        s.close()


def test_inherited_16956_split_timestamp_and_map_conflict_rejected():
    sealed = validate_trial_manifest_input(
        trial_key="rtm-inherit-check",
        batch_id="batch-inh",
        snapshot_id="snap-inh",
        item_count=1,
        sealed_payload={"items": {"a": {"item_key": "a", "arm": "x"}}},
        public_metadata={},
        created_by="unit_test",
    )
    bundle = {
        "schema_version": sealed.schema_version,
        "trial_key": sealed.trial_key,
        "batch_id": sealed.batch_id,
        "snapshot_id": sealed.snapshot_id,
        "item_count": sealed.item_count,
        "is_historical_backfill": False,
        "frozen_at": SEAL_TS.isoformat(),
        "historical_frozen_at": None,
        "manifest_sha256": sealed.manifest_sha256,
        "public_metadata": sealed.public_metadata,
        "sealed_payload": sealed.sealed_payload,
        "observations": [
            {"item_key": "a", "first_offered_at": (SEAL_TS + timedelta(seconds=2)).isoformat()},
            {"item_key": "a", "first_graded_at": (SEAL_TS + timedelta(seconds=1)).isoformat()},
        ],
    }
    assert verify_manifest_bundle(bundle).exit_code == EXIT_TEMPORAL_ERROR

    map_conflict = dict(bundle)
    map_conflict["observations"] = {
        "wrong-key": {
            "item_key": "a",
            "first_offered_at": (SEAL_TS + timedelta(seconds=2)).isoformat(),
            "first_graded_at": (SEAL_TS + timedelta(seconds=3)).isoformat(),
        }
    }
    assert verify_manifest_bundle(map_conflict).exit_code == EXIT_COVERAGE_ERROR


@pytest.mark.asyncio
@pytest.mark.parametrize("a_surface", ["classic", "arena"])
@pytest.mark.parametrize("b_side", ["a", "b"])
@pytest.mark.parametrize("input_order", ["a_then_b", "b_then_a"])
@pytest.mark.parametrize("mode", ["legacy_missing_first_ans", "restored_first_ans", "both_tracked"])
async def test_legacy_revised_arena_turn_never_earns_blind_credit(
    a_surface, b_side, input_order, mode
):
    """Checker #8229804897: all 8 arrangements + restored / both-tracked controls."""
    from app.services.taste_arena_service import _first_answered_at

    s, _eng = _make_sqlite_session()
    try:
        ikey = "item-rev-1"
        batch_id = "batch-rev-8"
        trial_key = f"rtm-rev-{a_surface}-{b_side}-{input_order}-{mode[:6]}".replace("_", "-")
        _seed_manifest(
            s,
            trial_key=trial_key,
            batch_id=batch_id,
            item_keys=[ikey],
        )

        # Grader A (user:11): fully tracked first view at +1s, answer at +2s.
        a_fs_payload = {
            "tracked_from_import": True,
            "arena_tracked_from_import": True,
            "items": {ikey: (SEAL_TS + timedelta(seconds=1)).isoformat()},
            "arena_timed": {ikey: (SEAL_TS + timedelta(seconds=1)).isoformat()},
        }
        _add_snapshot(s, f"label-drafts-first-shown:11:{batch_id}", "private-drafts-first-shown/v1", a_fs_payload)

        if a_surface == "classic":
            grade_a = RankingGrade(
                id=101,
                slate_id=batch_id,
                surface="label_private_draft",
                grader="user:11",
                expert=True,
                position=1,
                item_key=ikey,
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=2),
                served_card_json={"first_answered_at": (SEAL_TS + timedelta(seconds=2)).isoformat()},
            )
        else:
            grade_a = RankingGrade(
                id=101,
                slate_id="duel-a",
                surface="taste_arena_duel",
                grader="user:11",
                expert=True,
                position=1,
                item_key="duel-a",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=2),
                served_card_json={
                    "user_id": 11,
                    "draft_batch_a": batch_id,
                    "draft_key_a": ikey,
                    "first_answered_at": (SEAL_TS + timedelta(seconds=2)).isoformat(),
                },
            )

        # Grader B (user:22): Classic first view at +3s, Arena answer revised at +6s.
        b_prior_card = {
            "user_id": 22,
            f"draft_batch_{b_side}": batch_id,
            f"draft_key_{b_side}": ikey,
            "revised": True,
        }
        if mode == "legacy_missing_first_ans":
            b_first_ans = _first_answered_at(
                type("Row", (), {"served_card_json": b_prior_card, "graded_at": SEAL_TS + timedelta(seconds=6)})(),
                SEAL_TS + timedelta(seconds=6),
            )
            assert b_first_ans is None
            b_tracked_arena = False
            b_arena_timed: dict = {}
            b_offered = [f"{batch_id}:{ikey}"]
        elif mode == "restored_first_ans":
            b_first_ans = (SEAL_TS + timedelta(seconds=4)).isoformat()
            b_tracked_arena = False
            b_arena_timed = {}
            b_offered = [f"{batch_id}:{ikey}"]
        else:
            b_first_ans = (SEAL_TS + timedelta(seconds=4)).isoformat()
            b_tracked_arena = True
            b_arena_timed = {ikey: (SEAL_TS + timedelta(seconds=3)).isoformat()}
            b_offered = []

        _add_snapshot(
            s,
            f"label-drafts-first-shown:22:{batch_id}",
            "private-drafts-first-shown/v1",
            {
                "tracked_from_import": True,
                "arena_tracked_from_import": b_tracked_arena,
                "items": {ikey: (SEAL_TS + timedelta(seconds=3)).isoformat()},
                "arena_timed": b_arena_timed,
            },
        )
        _add_snapshot(
            s,
            "taste-arena-profile:22",
            "taste-arena-profile/v1",
            {"offered_draft_keys": b_offered, "served_duels": {}},
        )

        b_card = dict(b_prior_card)
        if b_first_ans is not None:
            b_card["first_answered_at"] = b_first_ans
        grade_b = RankingGrade(
            id=102,
            slate_id="duel-b",
            surface="taste_arena_duel",
            grader="user:22",
            expert=True,
            position=1,
            item_key="duel-b",
            grade="interesting",
            graded_at=SEAL_TS + timedelta(seconds=6),
            served_card_json=b_card,
        )

        ordered = (grade_a, grade_b) if input_order == "a_then_b" else (grade_b, grade_a)
        for row in ordered:
            s.add(row)
        s.commit()

        audit = await audit_trial_manifest_benchmark(_AsyncAdapter(s), trial_key)
        item = audit["items"][ikey]
        assert len(item["anonymized_grader_hashes"]) == 2
        assert audit["complete"] is True

        v_report = verify_joined_benchmark_bundle(audit)
        assert v_report.ok is True, v_report.errors
        assert v_report.exit_code == EXIT_OK

        if mode == "both_tracked":
            assert item["status"] == "blind_verified"
            assert audit["blind_credit_eligible"] == 1
            assert item["untracked_arena_deal"] is False
            assert item["grader_timeline_verified"] is True
        else:
            assert item["status"] == "unverified_missing_first_shown"
            assert audit["blind_credit_eligible"] == 0
            assert item["untracked_arena_deal"] is True
            assert item["grader_timeline_verified"] is False
    finally:
        s.close()


@pytest.mark.asyncio
async def test_legacy_revised_arena_turn_controls_a_alone_and_historical():
    """Checker #8229804897: A alone, missing first_answered_at without untimed deal, and historical control."""
    s, _eng = _make_sqlite_session()
    try:
        # Control 1: A alone (fully tracked) -> blind_verified, 1 credit.
        _seed_manifest(s, row_id=1, trial_key="rtm-ctrl-a-alone", batch_id="batch-a-alone", item_keys=["k1"])
        _add_snapshot(
            s,
            "label-drafts-first-shown:11:batch-a-alone",
            "private-drafts-first-shown/v1",
            {
                "tracked_from_import": True,
                "arena_tracked_from_import": True,
                "items": {"k1": (SEAL_TS + timedelta(seconds=1)).isoformat()},
            },
        )
        s.add(
            RankingGrade(
                id=201,
                slate_id="batch-a-alone",
                surface="label_private_draft",
                grader="user:11",
                expert=True,
                position=1,
                item_key="k1",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=2),
            )
        )

        # Control 2: B has NO untimed Arena deal, but first_answered_at is None (revised legacy turn)
        # alongside tracked A -> still 0 blind credit.
        _seed_manifest(s, row_id=2, trial_key="rtm-ctrl-miss-fa", batch_id="batch-miss-fa", item_keys=["k1"])
        for uid, ts in ((11, 1), (22, 3)):
            _add_snapshot(
                s,
                f"label-drafts-first-shown:{uid}:batch-miss-fa",
                "private-drafts-first-shown/v1",
                {
                    "tracked_from_import": True,
                    "arena_tracked_from_import": True,
                    "items": {"k1": (SEAL_TS + timedelta(seconds=ts)).isoformat()},
                    "arena_timed": {"k1": (SEAL_TS + timedelta(seconds=ts)).isoformat()},
                },
            )
        s.add(
            RankingGrade(
                id=202,
                slate_id="batch-miss-fa",
                surface="label_private_draft",
                grader="user:11",
                expert=True,
                position=1,
                item_key="k1",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=2),
            )
        )
        s.add(
            RankingGrade(
                id=203,
                slate_id="duel-miss",
                surface="taste_arena_duel",
                grader="user:22",
                expert=True,
                position=1,
                item_key="duel-miss",
                grade="interesting",
                graded_at=SEAL_TS + timedelta(seconds=6),
                served_card_json={
                    "user_id": 22,
                    "draft_batch_a": "batch-miss-fa",
                    "draft_key_a": "k1",
                    "revised": True,
                },
            )
        )

        # Control 3: historical backfill with same rows -> historical_backfill, 0 blind credit.
        _seed_manifest(
            s,
            row_id=3,
            trial_key="rtm-ctrl-hist",
            batch_id="batch-miss-fa",
            item_keys=["k1"],
            is_historical_backfill=True,
            historical_frozen_at=SEAL_TS - timedelta(days=1),
        )
        s.commit()

        a_alone = await audit_trial_manifest_benchmark(_AsyncAdapter(s), "rtm-ctrl-a-alone")
        assert a_alone["blind_credit_eligible"] == 1
        assert a_alone["items"]["k1"]["status"] == "blind_verified"
        assert verify_joined_benchmark_bundle(a_alone).ok is True

        miss_fa = await audit_trial_manifest_benchmark(_AsyncAdapter(s), "rtm-ctrl-miss-fa")
        assert miss_fa["blind_credit_eligible"] == 0
        assert miss_fa["items"]["k1"]["status"] == "unverified_missing_first_shown"
        assert miss_fa["items"]["k1"]["grader_timeline_verified"] is False
        assert verify_joined_benchmark_bundle(miss_fa).ok is True

        hist = await audit_trial_manifest_benchmark(_AsyncAdapter(s), "rtm-ctrl-hist")
        assert hist["blind_credit_eligible"] == 0
        assert hist["items"]["k1"]["status"] == "historical_backfill"
        assert verify_joined_benchmark_bundle(hist).ok is True
    finally:
        s.close()
