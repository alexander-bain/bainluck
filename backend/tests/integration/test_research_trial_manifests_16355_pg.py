"""Real-PostgreSQL adversarial gate for ``research_trial_manifests`` (#16355).

Proves against a real PostgreSQL instance (PG 14 locally; PG 15/17 in CI):
1. Alembic migration ``trial_manifests_16355`` runs ``upgrade() -> downgrade() -> upgrade()``
   cleanly with zero modifications to existing tables.
2. DB-level triggers reject ``UPDATE``, ``DELETE``, and ``TRUNCATE`` (SQLSTATE ``55000``).
3. DB-level ``CHECK`` constraints reject bad hex digests, non-positive ``item_count``,
   invalid ``trial_key``, live rows with ``historical_frozen_at``, and historical rows
   missing ``historical_frozen_at``.
4. Duplicate writes: identical replays are idempotent (``already_sealed=True``);
   conflicting writes raise ``ManifestConflictError`` leaving the original row intact.
5. Digest mismatch is refused before any DB write.
6. Concurrent writers (12 independent connections via ``asyncio.gather``):
   - 12 identical writes -> exactly 1 row, 1 insert + 11 idempotent replays.
   - 12 conflicting writes -> exactly 1 winner persists intact, 11 conflicts, zero corruption.
7. Zero sealed-label leakage: unsealed queries never even ``SELECT`` ``sealed_payload``
   and never expose sealed sentinel values.
8. Tamper detection: out-of-band mutation (simulated by disabling trigger in test)
   causes ``export_trial_manifest(..., include_sealed=True)`` to fail closed with
   ``ManifestIntegrityError``.
9. Read-only CLI script ``scripts/evals/export_trial_manifest.py --verify-only``
   succeeds with exit code ``0``, ``digest_verified: true``, and zero sealed output.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import DurableStateSnapshot, RankingGrade
from app.services.trial_manifests import (
    audit_trial_manifest_benchmark,
    export_trial_manifest,
    get_unsealed_trial_manifest,
    list_unsealed_trial_manifests,
    seal_trial_manifest,
)
from app.utils.trial_manifest_contract import (
    ManifestConflictError,
    ManifestDigestMismatchError,
    ManifestIntegrityError,
    ManifestValidationError,
    compute_manifest_sha256,
    validate_trial_manifest_input,
)

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason="set SEARCH_TEST_DATABASE_URL to run real-Postgres #16355 manifest gate",
    ),
]

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION_PATH = BACKEND_DIR / "alembic" / "versions" / "trial_manifests_16355.py"
CLI_PATH = BACKEND_DIR / "scripts" / "evals" / "export_trial_manifest.py"
SEALED_SENTINEL = "SEALED_SECRET_ARM_BETA_7741"
HIST_TS = datetime(2024, 4, 10, 9, 30, 0, tzinfo=timezone.utc)


def _load_migration():
    spec = importlib.util.spec_from_file_location("trial_manifests_16355", MIGRATION_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _sync_url(async_url: str) -> str:
    return async_url.replace("postgresql+asyncpg://", "postgresql://")


def _sample_manifest(
    trial_key: str,
    *,
    arm: str = SEALED_SENTINEL,
    is_historical_backfill: bool = False,
    historical_frozen_at: datetime | None = None,
) -> dict:
    return {
        "trial_key": trial_key,
        "batch_id": "harbor-batch-12",
        "snapshot_id": "snap-12",
        "item_count": 2,
        "public_metadata": {"wave": 12, "surface": "arena"},
        "sealed_payload": {
            "items": {
                "h-0": {
                    "item_key": "h-0",
                    "arm": arm,
                    "generator_family": "fam_one",
                    "frozen_scores": {"e1": 0.72, "rank": 1, "ratio": 1.0},
                },
                "h-1": {
                    "item_key": "h-1",
                    "arm": "arm_control",
                    "generator_family": "fam_two",
                    "frozen_scores": {"e1": 0.58, "rank": 2, "ratio": 0.5},
                },
            }
        },
        "is_historical_backfill": is_historical_backfill,
        "historical_frozen_at": historical_frozen_at,
        "created_by": "pg_gate",
    }


@pytest.fixture
async def pg_env():
    """Run the real Alembic migration upgrade->downgrade->upgrade on the test DB."""
    mig = _load_migration()
    sync_eng = create_engine(_sync_url(DB_URL))

    def _run_op(fn_name: str):
        with sync_eng.begin() as conn:
            ctx = MigrationContext.configure(conn)
            op = Operations(ctx)
            # alembic.op delegates to the module-level proxy bound via Operations.context.
            import alembic.op as op_proxy

            orig = getattr(op_proxy, "_proxy", None)
            with Operations.context(ctx):
                getattr(mig, fn_name)()
            _ = orig

    # Clean slate, then prove upgrade -> downgrade -> upgrade!
    with sync_eng.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS research_trial_manifests CASCADE"))
        conn.execute(
            text("DROP FUNCTION IF EXISTS reject_research_trial_manifest_mutation() CASCADE")
        )
        conn.execute(
            text("DROP FUNCTION IF EXISTS reject_research_trial_manifest_truncate() CASCADE")
        )
        RankingGrade.__table__.create(conn, checkfirst=True)
        DurableStateSnapshot.__table__.create(conn, checkfirst=True)

    _run_op("upgrade")
    _run_op("downgrade")
    _run_op("upgrade")

    async_eng = create_async_engine(DB_URL, pool_size=16, max_overflow=4)
    maker = async_sessionmaker(async_eng, class_=AsyncSession, expire_on_commit=False)
    try:
        yield async_eng, maker
    finally:
        await async_eng.dispose()
        with sync_eng.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS research_trial_manifests CASCADE"))
            conn.execute(
                text(
                    "DROP FUNCTION IF EXISTS reject_research_trial_manifest_mutation() CASCADE"
                )
            )
            conn.execute(
                text(
                    "DROP FUNCTION IF EXISTS reject_research_trial_manifest_truncate() CASCADE"
                )
            )
        sync_eng.dispose()


async def test_immutability_triggers_and_check_constraints(pg_env):
    _eng, maker = pg_env
    async with maker() as s:
        doc, already = await seal_trial_manifest(
            s, **_sample_manifest("rtm-immut-1"), commit=True
        )
        assert already is False
        assert SEALED_SENTINEL not in json.dumps(doc)
        assert doc["frozen_at"] is not None

    # UPDATE forbidden (every column).
    for stmt_sql in (
        "UPDATE research_trial_manifests SET public_metadata = jsonb_build_object('x', 1) WHERE trial_key = 'rtm-immut-1'",
        "UPDATE research_trial_manifests SET sealed_payload = '{}'::jsonb WHERE trial_key = 'rtm-immut-1'",
        "UPDATE research_trial_manifests SET manifest_sha256 = repeat('a', 64) WHERE trial_key = 'rtm-immut-1'",
        "UPDATE research_trial_manifests SET frozen_at = now() WHERE trial_key = 'rtm-immut-1'",
    ):
        async with maker() as s:
            with pytest.raises(DBAPIError, match="write-once and immutable"):
                await s.execute(text(stmt_sql))
                await s.commit()

    # DELETE forbidden.
    async with maker() as s:
        with pytest.raises(DBAPIError, match="write-once and immutable"):
            await s.execute(
                text("DELETE FROM research_trial_manifests WHERE trial_key = 'rtm-immut-1'")
            )
            await s.commit()

    # TRUNCATE forbidden.
    async with maker() as s:
        with pytest.raises(DBAPIError, match="TRUNCATE is forbidden"):
            await s.execute(text("TRUNCATE TABLE research_trial_manifests"))
            await s.commit()

    # CHECK constraints reject bad rows even via raw SQL.
    valid_sha = "a" * 64
    for bad_sql in (
        f"INSERT INTO research_trial_manifests (trial_key, batch_id, snapshot_id, schema_version, manifest_sha256, item_count, is_historical_backfill, sealed_payload) VALUES ('bad_1', 'b', 's', 'research-trial-manifest/v1', 'short', 1, false, '{{}}'::jsonb)",
        f"INSERT INTO research_trial_manifests (trial_key, batch_id, snapshot_id, schema_version, manifest_sha256, item_count, is_historical_backfill, sealed_payload) VALUES ('bad_2', 'b', 's', 'research-trial-manifest/v1', '{valid_sha}', 0, false, '{{}}'::jsonb)",
        f"INSERT INTO research_trial_manifests (trial_key, batch_id, snapshot_id, schema_version, manifest_sha256, item_count, is_historical_backfill, historical_frozen_at, sealed_payload) VALUES ('bad_3', 'b', 's', 'research-trial-manifest/v1', '{valid_sha}', 1, false, now(), '{{}}'::jsonb)",
        f"INSERT INTO research_trial_manifests (trial_key, batch_id, snapshot_id, schema_version, manifest_sha256, item_count, is_historical_backfill, historical_frozen_at, sealed_payload) VALUES ('bad_4', 'b', 's', 'research-trial-manifest/v1', '{valid_sha}', 1, true, NULL, '{{}}'::jsonb)",
        f"INSERT INTO research_trial_manifests (trial_key, batch_id, snapshot_id, schema_version, manifest_sha256, item_count, is_historical_backfill, sealed_payload) VALUES ('UPPER_BAD', 'b', 's', 'research-trial-manifest/v1', '{valid_sha}', 1, false, '{{}}'::jsonb)",
    ):
        async with maker() as s:
            with pytest.raises(IntegrityError):
                await s.execute(text(bad_sql))
                await s.commit()


async def test_duplicate_digest_mismatch_and_concurrent_writers(pg_env):
    _eng, maker = pg_env

    # Digest mismatch refused before any row is written.
    async with maker() as s:
        with pytest.raises(ManifestDigestMismatchError):
            await seal_trial_manifest(
                s,
                **_sample_manifest("rtm-bad-sha"),
                expected_sha256="f" * 64,
                commit=True,
            )

    # Missing-forecast count mismatch (2 vs 1, 50 vs 49) and key mismatch refused before DB write.
    for bad_key, bad_count, bad_payload in (
        (
            "rtm-miss-2-1",
            2,
            {"items": {"h-0": {"item_key": "h-0", "arm": SEALED_SENTINEL}}},
        ),
        (
            "rtm-miss-50-49",
            50,
            {
                "items": {
                    f"h-{i}": {"item_key": f"h-{i}", "arm": "arm_alpha"}
                    for i in range(49)
                }
            },
        ),
        (
            "rtm-bad-map-key",
            2,
            {
                "items": {
                    "h-0": {"item_key": "h-0", "arm": "arm_alpha"},
                    "h-1": {"item_key": "h-other", "arm": "arm_beta"},
                }
            },
        ),
    ):
        kw = _sample_manifest(bad_key)
        kw["item_count"] = bad_count
        kw["sealed_payload"] = bad_payload
        async with maker() as s:
            with pytest.raises(ManifestValidationError):
                await seal_trial_manifest(s, **kw, commit=True)

    async with maker() as s:
        cnt = (
            await s.execute(
                text(
                    "SELECT count(*) FROM research_trial_manifests "
                    "WHERE trial_key IN ('rtm-bad-sha', 'rtm-miss-2-1', 'rtm-miss-50-49', 'rtm-bad-map-key')"
                )
            )
        ).scalar_one()
        assert cnt == 0

    # 12 identical concurrent writers: exactly 1 inserts, 11 idempotent replays.
    async def _write_same():
        async with maker() as s:
            return await seal_trial_manifest(
                s, **_sample_manifest("rtm-race-same"), commit=True
            )

    same_results = await asyncio.gather(*[_write_same() for _ in range(12)])
    assert sum(1 for _d, already in same_results if not already) == 1
    assert sum(1 for _d, already in same_results if already) == 11
    digests = {d["manifest_sha256"] for d, _a in same_results}
    assert len(digests) == 1

    # 12 conflicting concurrent writers: exactly 1 wins, 11 rejected with ManifestConflictError.
    async def _write_conflict(idx: int):
        async with maker() as s:
            try:
                doc, already = await seal_trial_manifest(
                    s,
                    **_sample_manifest("rtm-race-conflict", arm=f"arm_variant_{idx}"),
                    commit=True,
                )
                return ("ok", doc["manifest_sha256"], already)
            except ManifestConflictError:
                return ("conflict", None, None)

    conflict_results = await asyncio.gather(*[_write_conflict(i) for i in range(12)])
    winners = [r for r in conflict_results if r[0] == "ok"]
    conflicts = [r for r in conflict_results if r[0] == "conflict"]
    assert len(winners) == 1
    assert winners[0][2] is False
    assert len(conflicts) == 11

    # Stored row is completely intact and passes SHA-256 verification.
    async with maker() as s:
        full = await export_trial_manifest(
            s, "rtm-race-conflict", include_sealed=True
        )
        assert full["digest_verified"] is True
        assert full["manifest_sha256"] == winners[0][1]


async def test_zero_sealed_leakage_sql_and_tamper_fail_closed_and_cli(pg_env):
    eng, maker = pg_env
    sql_log: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _ctx, _many):
        sql_log.append(statement)

    event.listen(eng.sync_engine, "before_cursor_execute", _capture)
    try:
        async with maker() as s:
            await seal_trial_manifest(
                s,
                **_sample_manifest(
                    "rtm-hist-1",
                    is_historical_backfill=True,
                    historical_frozen_at=HIST_TS,
                ),
                commit=True,
            )

        sql_log.clear()
        async with maker() as s:
            listed = await list_unsealed_trial_manifests(s, batch_id="harbor-batch-12")
            single = await get_unsealed_trial_manifest(s, "rtm-hist-1")
            exported = await export_trial_manifest(
                s, "rtm-hist-1", include_sealed=False
            )

        assert len(listed) == 1
        for obj in (listed[0], single, exported):
            assert "sealed_payload" not in obj
            assert SEALED_SENTINEL not in json.dumps(obj)
            assert obj["is_historical_backfill"] is True

        # Unsealed SELECT statements must NEVER even reference sealed_payload.
        assert sql_log
        for q in sql_log:
            assert "sealed_payload" not in q, f"unsealed SQL touched sealed_payload: {q}"

        # Authorized sealed export verifies JSONB round-trip SHA-256 (incl. 1.0 float vs 1 int).
        async with maker() as s:
            sealed = await export_trial_manifest(s, "rtm-hist-1", include_sealed=True)
        assert sealed["digest_verified"] is True
        assert SEALED_SENTINEL in json.dumps(sealed["sealed_payload"])

        # Offline Slice 2 verifier accepts exported DB bundle with zero secrets.
        verifier_cli = BACKEND_DIR / "scripts" / "evals" / "verify_trial_manifest.py"
        v_proc = subprocess.run(
            [sys.executable, str(verifier_cli), "--input", "-"],
            input=json.dumps(sealed),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert v_proc.returncode == 0, v_proc.stderr
        assert json.loads(v_proc.stdout)["ok"] is True
        assert SEALED_SENTINEL not in v_proc.stdout
        # Historical backfill fails --require-live with exit code 5.
        v_live = subprocess.run(
            [sys.executable, str(verifier_cli), "--input", "-", "--require-live"],
            input=json.dumps(sealed),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert v_live.returncode == 5

        # Slice 3 real-Postgres joined benchmark audit (live DB-stamped seal +
        # Classic grade + unanswered pre-seal Arena offer for #16490).
        from datetime import timedelta as _td

        async with maker() as s:
            live_doc, _ = await seal_trial_manifest(
                s, **_sample_manifest("rtm-slice3-live"), commit=True
            )
            sealed_dt = datetime.fromisoformat(live_doc["frozen_at"])
            # h-0: Classic post-seal first_shown + post-seal answer -> blind_verified.
            # h-1: unanswered pre-seal Arena offer (#16490) -> pre_seal_contaminated.
            s.add(
                RankingGrade(
                    slate_id="harbor-batch-12",
                    surface="label_private_draft",
                    grader="user:99",
                    expert=True,
                    position=1,
                    item_key="h-0",
                    grade="interesting",
                    graded_at=sealed_dt + _td(seconds=30),
                )
            )
            s.add(
                DurableStateSnapshot(
                    identity="label-drafts-first-shown:99:harbor-batch-12",
                    schema_version="private-drafts-first-shown/v1",
                    generation=1,
                    generated_at=sealed_dt + _td(seconds=10),
                    payload={
                        "tracked_from_import": True,
                        "arena_tracked_from_import": True,
                        "items": {"h-0": (sealed_dt + _td(seconds=5)).isoformat()},
                    },
                    checksum="1" * 64,
                    complete=True,
                    source="pg_gate",
                )
            )
            s.add(
                DurableStateSnapshot(
                    identity="taste-arena-profile:99",
                    schema_version="taste-arena-profile/v1",
                    generation=1,
                    generated_at=sealed_dt + _td(seconds=10),
                    payload={
                        "served_duels": {
                            "d-pre": {
                                "offered_at": (sealed_dt - _td(seconds=5)).isoformat(),
                                "card_a": {
                                    "draft_batch_id": "harbor-batch-12",
                                    "draft_item_key": "h-1",
                                },
                            }
                        }
                    },
                    checksum="2" * 64,
                    complete=True,
                    source="pg_gate",
                )
            )
            await s.commit()

            joined = await audit_trial_manifest_benchmark(s, "rtm-slice3-live")
            assert joined["counts"] == {
                "blind_verified": 1,
                "pre_seal_contaminated": 1,
                "unverified_missing_first_shown": 0,
                "historical_backfill": 0,
                "pending_unanswered": 0,
            }
            assert joined["blind_credit_eligible"] == 1
            assert SEALED_SENTINEL not in json.dumps(joined)
            assert "user:99" not in json.dumps(joined)

        j_proc = subprocess.run(
            [sys.executable, str(verifier_cli), "--input", "-", "--require-live"],
            input=json.dumps(joined),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert j_proc.returncode == 0, j_proc.stderr
        assert json.loads(j_proc.stdout)["counts"] == joined["counts"]
        assert SEALED_SENTINEL not in j_proc.stdout

        # Clean up only the synthetic rows inserted by this test.
        async with maker() as s:
            await s.execute(
                text(
                    "DELETE FROM ranking_grades "
                    "WHERE slate_id = 'harbor-batch-12' AND grader = 'user:99'"
                )
            )
            await s.execute(
                text(
                    "DELETE FROM durable_state_snapshots "
                    "WHERE source = 'pg_gate' AND identity IN "
                    "('label-drafts-first-shown:99:harbor-batch-12', 'taste-arena-profile:99')"
                )
            )
            await s.commit()

        # CLI --verify-only prints digest_verified=true and NO sealed sentinel.
        proc = subprocess.run(
            [
                sys.executable,
                str(CLI_PATH),
                "--trial-key",
                "rtm-hist-1",
                "--verify-only",
                "--database-url",
                DB_URL,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        cli_out = json.loads(proc.stdout)
        assert cli_out["digest_verified"] is True
        assert cli_out["is_historical_backfill"] is True
        assert SEALED_SENTINEL not in proc.stdout

        # Simulate out-of-band tampering (disable trigger temporarily in test only).
        async with maker() as s:
            await s.execute(
                text(
                    "ALTER TABLE research_trial_manifests DISABLE TRIGGER trg_research_trial_manifest_immutable"
                )
            )
            await s.execute(
                text(
                    "UPDATE research_trial_manifests "
                    "SET sealed_payload = '{\"items\":{\"h-0\":{\"arm\":\"corrupted\"}}}'::jsonb "
                    "WHERE trial_key = 'rtm-hist-1'"
                )
            )
            await s.execute(
                text(
                    "ALTER TABLE research_trial_manifests ENABLE TRIGGER trg_research_trial_manifest_immutable"
                )
            )
            await s.commit()

        async with maker() as s:
            with pytest.raises(ManifestIntegrityError):
                await export_trial_manifest(s, "rtm-hist-1", include_sealed=True)
    finally:
        event.remove(eng.sync_engine, "before_cursor_execute", _capture)
