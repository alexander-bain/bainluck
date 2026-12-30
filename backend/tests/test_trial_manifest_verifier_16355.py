"""Unit and CLI tests for #16355 Slice 2 offline trial manifest verifier."""

from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

from app.utils import trial_manifest_contract as contract
from app.utils import trial_manifest_verifier as verifier

CLI_PATH = Path(__file__).resolve().parents[1] / "scripts" / "evals" / "verify_trial_manifest.py"
SECRET_ARM = "SEALED_SECRET_ARM_GAMMA_5512"


def _portable_bundle(**overrides) -> dict:
    items = {
        "k-0": {"item_key": "k-0", "arm": SECRET_ARM, "score": 0.71},
        "k-1": {"item_key": "k-1", "arm": "arm_control", "score": 0.42},
    }
    sealed_at = "2024-06-01T10:00:00+00:00"
    trial_key = "harbor-slice2-wave-1"
    doc: dict = {
        "trial_key": trial_key,
        "sealed_at": sealed_at,
        "item_count": 2,
        "items": items,
        "manifest_sha256": verifier.compute_portable_bundle_sha256(
            trial_key=trial_key,
            sealed_at=sealed_at,
            items=items,
        ),
        "observations": [
            {
                "item_key": "k-0",
                "first_offered_at": "2024-06-01T10:01:00+00:00",
                "first_graded_at": "2024-06-01T10:02:00+00:00",
            },
            {
                "item_key": "k-1",
                "first_offered_at": "2024-06-01T10:03:00+00:00",
                "first_graded_at": "2024-06-01T10:03:00+00:00",
            },
        ],
    }
    doc.update(overrides)
    return doc


def _exported_db_bundle(**overrides) -> dict:
    validated = contract.validate_trial_manifest_input(
        trial_key="harbor-db-wave-1",
        batch_id="harbor-wave-1",
        snapshot_id="snap-1",
        item_count=2,
        public_metadata={"wave": 1, "surface": "classic"},
        sealed_payload={
            "items": {
                "k-0": {"item_key": "k-0", "arm": SECRET_ARM, "score": 0.71},
                "k-1": {"item_key": "k-1", "arm": "arm_control", "score": 0.42},
            }
        },
        is_historical_backfill=False,
    )
    doc: dict = {
        "trial_key": validated.trial_key,
        "batch_id": validated.batch_id,
        "snapshot_id": validated.snapshot_id,
        "schema_version": validated.schema_version,
        "manifest_sha256": validated.manifest_sha256,
        "item_count": validated.item_count,
        "is_historical_backfill": False,
        "frozen_at": "2024-06-01T10:00:00+00:00",
        "historical_frozen_at": None,
        "public_metadata": validated.public_metadata,
        "sealed_payload": validated.sealed_payload,
        "observations": [
            {
                "item_key": "k-0",
                "first_offered_at": "2024-06-01T10:05:00+00:00",
                "first_graded_at": "2024-06-01T10:06:00+00:00",
            }
        ],
    }
    doc.update(overrides)
    return doc


def test_portable_and_exported_bundles_pass_with_key_permutation_invariance():
    p = _portable_bundle()
    r1 = verifier.verify_manifest_bundle(p, expected_item_keys=["k-1", "k-0"])
    assert r1.ok is True
    assert r1.exit_code == verifier.EXIT_OK
    assert r1.checked_observations == 2
    assert SECRET_ARM not in json.dumps(r1.to_dict())

    # Deeply reverse dict key order — canonical SHA-256 must stay identical.
    shuffled = {
        "items": {
            "k-1": {"score": 0.42, "arm": "arm_control", "item_key": "k-1"},
            "k-0": {"score": 0.71, "arm": SECRET_ARM, "item_key": "k-0"},
        },
        "sealed_at": "2024-06-01T10:00:00Z",
        "trial_key": p["trial_key"],
        "manifest_sha256": p["manifest_sha256"],
        "item_count": 2,
    }
    r2 = verifier.verify_manifest_bundle(shuffled)
    assert r2.ok is True
    assert r2.exit_code == verifier.EXIT_OK

    # Exported DB manifest bundle verifies identically without any secrets.
    e = _exported_db_bundle()
    r3 = verifier.verify_manifest_bundle(e, require_live_provenance=True)
    assert r3.ok is True
    assert r3.format == "exported_db_manifest"
    assert SECRET_ARM not in json.dumps(r3.to_dict())


def test_tampered_content_and_digest_mismatch_return_exit_3():
    tampered = deepcopy(_portable_bundle())
    tampered["items"]["k-0"]["score"] = 0.99
    r1 = verifier.verify_manifest_bundle(tampered)
    assert r1.ok is False and r1.exit_code == verifier.EXIT_DIGEST_MISMATCH

    bad_time = deepcopy(_portable_bundle())
    bad_time["sealed_at"] = "2024-06-01T09:59:59+00:00"
    r2 = verifier.verify_manifest_bundle(bad_time)
    assert r2.ok is False and r2.exit_code == verifier.EXIT_DIGEST_MISMATCH

    tampered_db = deepcopy(_exported_db_bundle())
    tampered_db["sealed_payload"]["items"]["k-0"]["arm"] = "forged"
    r3 = verifier.verify_manifest_bundle(tampered_db)
    assert r3.ok is False and r3.exit_code == verifier.EXIT_DIGEST_MISMATCH

    bad_hex = _portable_bundle(manifest_sha256="not-a-hex-digest")
    assert verifier.verify_manifest_bundle(bad_hex).exit_code == verifier.EXIT_DIGEST_MISMATCH


def test_coverage_errors_return_exit_4():
    missing_one = _portable_bundle(
        item_count=2,
        items={"k-0": {"item_key": "k-0", "arm": SECRET_ARM, "score": 0.71}},
    )
    assert verifier.verify_manifest_bundle(missing_one).exit_code == verifier.EXIT_COVERAGE_ERROR

    mismatched_inner = _portable_bundle(
        items={
            "k-0": {"item_key": "k-0", "arm": SECRET_ARM},
            "k-1": {"item_key": "k-wrong", "arm": "arm_control"},
        }
    )
    assert verifier.verify_manifest_bundle(mismatched_inner).exit_code == verifier.EXIT_COVERAGE_ERROR

    # Missing expected external key.
    r_ext = verifier.verify_manifest_bundle(
        _portable_bundle(), expected_item_keys=["k-0", "k-1", "k-2"]
    )
    assert r_ext.exit_code == verifier.EXIT_COVERAGE_ERROR

    # Observation references unsealed item.
    extra_obs = _portable_bundle(
        observations=[
            {
                "item_key": "k-unknown",
                "first_offered_at": "2024-06-01T10:01:00+00:00",
            }
        ]
    )
    assert verifier.verify_manifest_bundle(extra_obs).exit_code == verifier.EXIT_COVERAGE_ERROR


def test_temporal_ordering_and_require_live_return_exit_5():
    # sealed_at == first_offered_at (not strictly before)
    eq_offer = _portable_bundle(
        observations=[
            {
                "item_key": "k-0",
                "first_offered_at": "2024-06-01T10:00:00+00:00",
                "first_graded_at": "2024-06-01T10:02:00+00:00",
            }
        ]
    )
    assert verifier.verify_manifest_bundle(eq_offer).exit_code == verifier.EXIT_TEMPORAL_ERROR

    # sealed_at > first_graded_at
    post_grade = _portable_bundle(
        observations=[
            {
                "item_key": "k-0",
                "first_graded_at": "2024-06-01T09:59:00+00:00",
            }
        ]
    )
    assert verifier.verify_manifest_bundle(post_grade).exit_code == verifier.EXIT_TEMPORAL_ERROR

    # first_offered_at > first_graded_at
    reversed_obs = _portable_bundle(
        observations=[
            {
                "item_key": "k-0",
                "first_offered_at": "2024-06-01T10:05:00+00:00",
                "first_graded_at": "2024-06-01T10:04:00+00:00",
            }
        ]
    )
    assert verifier.verify_manifest_bundle(reversed_obs).exit_code == verifier.EXIT_TEMPORAL_ERROR

    # Historical backfill refused under --require-live.
    hist_validated = contract.validate_trial_manifest_input(
        trial_key="harbor-hist-1",
        batch_id="harbor-wave-1",
        snapshot_id="snap-h",
        item_count=1,
        sealed_payload={"items": {"k-0": {"item_key": "k-0", "arm": "a"}}},
        is_historical_backfill=True,
        historical_frozen_at="2024-05-01T08:00:00+00:00",
    )
    hist_doc = {
        "trial_key": hist_validated.trial_key,
        "batch_id": hist_validated.batch_id,
        "snapshot_id": hist_validated.snapshot_id,
        "schema_version": hist_validated.schema_version,
        "manifest_sha256": hist_validated.manifest_sha256,
        "item_count": 1,
        "is_historical_backfill": True,
        "frozen_at": "2024-06-01T08:00:00+00:00",
        "historical_frozen_at": "2024-05-01T08:00:00+00:00",
        "public_metadata": {},
        "sealed_payload": hist_validated.sealed_payload,
    }
    assert verifier.verify_manifest_bundle(hist_doc, require_live_provenance=False).ok is True
    assert (
        verifier.verify_manifest_bundle(hist_doc, require_live_provenance=True).exit_code
        == verifier.EXIT_TEMPORAL_ERROR
    )


def test_malformed_json_and_nan_return_exit_2():
    assert verifier.verify_manifest_json_text("{not json").exit_code == verifier.EXIT_MALFORMED
    assert (
        verifier.verify_manifest_json_text('{"trial_key":"t","score":NaN}').exit_code
        == verifier.EXIT_MALFORMED
    )
    assert verifier.verify_manifest_bundle({"trial_key": ""}).exit_code == verifier.EXIT_MALFORMED


def test_cli_end_to_end_exit_codes_and_no_secret_echo(tmp_path: Path):
    good_file = tmp_path / "good.json"
    good_file.write_text(json.dumps(_portable_bundle()), encoding="utf-8")
    keys_file = tmp_path / "keys.txt"
    keys_file.write_text("k-0\nk-1\n", encoding="utf-8")

    # Pass + zero sealed echo.
    ok_proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "--input", str(good_file), "--expected-keys", str(keys_file)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert ok_proc.returncode == 0, ok_proc.stderr
    assert json.loads(ok_proc.stdout)["ok"] is True
    assert SECRET_ARM not in ok_proc.stdout

    # --print-digest prints canonical digest without sealed items.
    dig_proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "--input", str(good_file), "--print-digest"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert dig_proc.returncode == 0, dig_proc.stderr
    dig_out = json.loads(dig_proc.stdout)
    assert dig_out["manifest_sha256"] == _portable_bundle()["manifest_sha256"]
    assert SECRET_ARM not in dig_proc.stdout

    # Tampered file exits 3.
    bad_file = tmp_path / "bad.json"
    tampered = deepcopy(_portable_bundle())
    tampered["items"]["k-1"]["score"] = 0.01
    bad_file.write_text(json.dumps(tampered), encoding="utf-8")
    bad_proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "--input", str(bad_file)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert bad_proc.returncode == 3

    # Post-offer timestamp via stdin exits 5.
    late = _portable_bundle(
        observations=[{"item_key": "k-0", "first_offered_at": "2024-06-01T09:00:00+00:00"}]
    )
    late_proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "--input", "-"],
        input=json.dumps(late),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert late_proc.returncode == 5


def test_checker_cross_record_timing_map_conflicts_and_strict_inputs():
    """Regressions for Checker #8210001810 on PR #16956."""
    # Seal at 2024-06-01T10:00:00Z (analogous to noon PT).
    t_plus_1s = "2024-06-01T10:00:01+00:00"
    t_plus_2s = "2024-06-01T10:00:02+00:00"

    # 1a. Split across two entries in `observations`: offered=+2s, graded=+1s -> exit 5.
    split_obs = _portable_bundle(
        observations=[
            {"item_key": "k-0", "first_offered_at": t_plus_2s},
            {"item_key": "k-0", "first_graded_at": t_plus_1s},
        ]
    )
    assert verifier.verify_manifest_bundle(split_obs).exit_code == verifier.EXIT_TEMPORAL_ERROR
    cli_split_obs = subprocess.run(
        [sys.executable, str(CLI_PATH), "--input", "-"],
        input=json.dumps(split_obs),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert cli_split_obs.returncode == verifier.EXIT_TEMPORAL_ERROR

    # 1b. Split across `offers` and `observations`: offered=+2s, graded=+1s -> exit 5.
    split_sections = _portable_bundle(
        offers=[{"item_key": "k-0", "first_offered_at": t_plus_2s}],
        observations=[{"item_key": "k-0", "first_graded_at": t_plus_1s}],
    )
    assert verifier.verify_manifest_bundle(split_sections).exit_code == verifier.EXIT_TEMPORAL_ERROR

    # 1c. Split across `offers` and `grades`: offered=+2s, graded=+1s -> exit 5.
    split_og = _portable_bundle(
        offers=[{"item_key": "k-0", "first_offered_at": t_plus_2s}],
        grades=[{"item_key": "k-0", "first_graded_at": t_plus_1s}],
        observations=[],
    )
    assert verifier.verify_manifest_bundle(split_og).exit_code == verifier.EXIT_TEMPORAL_ERROR

    # 1d. Valid split (offered=+1s, graded=+2s across separate records) -> exit 0.
    valid_split = _portable_bundle(
        offers=[{"item_key": "k-0", "first_offered_at": t_plus_1s}],
        observations=[{"item_key": "k-0", "first_graded_at": t_plus_2s}],
    )
    assert verifier.verify_manifest_bundle(valid_split).exit_code == verifier.EXIT_OK

    # 2a. Observation map with unknown outer key and valid inner item_key -> exit 4.
    unknown_outer = _portable_bundle(
        observations={
            "k-unknown": {
                "item_key": "k-0",
                "first_offered_at": t_plus_1s,
            }
        }
    )
    assert verifier.verify_manifest_bundle(unknown_outer).exit_code == verifier.EXIT_COVERAGE_ERROR

    # 2b. Known outer key disagreeing with inner item_key -> exit 4.
    disagree_keys = _portable_bundle(
        offers={
            "k-0": {
                "item_key": "k-1",
                "first_offered_at": t_plus_1s,
            }
        },
        observations=[],
    )
    assert verifier.verify_manifest_bundle(disagree_keys).exit_code == verifier.EXIT_COVERAGE_ERROR

    # 3a. Empty-string timestamps at top level and inside records -> exit 2.
    for empty_case in (
        _portable_bundle(first_offered_at=""),
        _portable_bundle(first_graded_at=""),
        _portable_bundle(sealed_at=""),
        _portable_bundle(observations=[{"item_key": "k-0", "first_offered_at": ""}]),
        _portable_bundle(observations=[{"item_key": "k-0", "first_graded_at": ""}]),
        _portable_bundle(offers=[{"item_key": "k-0", "first_shown_at": "   "}]),
    ):
        assert verifier.verify_manifest_bundle(empty_case).exit_code == verifier.EXIT_MALFORMED

    # 3b. Numeric expected_item_keys -> JSON exit 2 (never uncaught TypeError).
    num_keys = _portable_bundle(expected_item_keys=123)
    assert verifier.verify_manifest_bundle(num_keys).exit_code == verifier.EXIT_MALFORMED
    cli_num_keys = subprocess.run(
        [sys.executable, str(CLI_PATH), "--input", "-"],
        input=json.dumps(num_keys),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert cli_num_keys.returncode == verifier.EXIT_MALFORMED
    assert json.loads(cli_num_keys.stdout)["exit_code"] == verifier.EXIT_MALFORMED

    # 3c. List with non-string element -> exit 2.
    mixed_keys = _portable_bundle(expected_item_keys=["k-0", 123])
    assert verifier.verify_manifest_bundle(mixed_keys).exit_code == verifier.EXIT_MALFORMED
