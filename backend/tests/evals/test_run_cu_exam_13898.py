"""Test the offline sealed-exam adapter with made-up cases and predictions."""

import json

import pytest

from scripts.draw_cu_eval_sets import (
    DEV_PATH,
    DRAW_SEED,
    MANIFEST_PATH,
    QUARTERLY_REFRESH_RULE,
    SEALED_PATH,
    canonical_json_bytes,
    sha256_bytes,
)
from scripts import run_cu_exam_13898 as exam
from scripts.run_cu_exam_13898 import build_exam_receipt, fixture_predictions


@pytest.fixture
def frozen_files(monkeypatch):
    sealed = {
        "dataset": "sealed",
        "seed": DRAW_SEED,
        "markets": [
            {
                "market_id": i,
                "title": f"Port City event {i}",
                "draw_bucket": "reader_weighted" if i <= 200 else "roster_spread",
            }
            for i in range(1, 301)
        ],
    }
    dev = {
        "dataset": "development",
        "seed": DRAW_SEED,
        "markets": [
            {
                "market_id": i,
                "title": f"Lake Bluff event {i}",
                "draw_bucket": "pilot_50" if i <= 350 else "reader_weighted",
            }
            for i in range(301, 501)
        ],
    }
    files = {
        SEALED_PATH.name: canonical_json_bytes(sealed),
        DEV_PATH.name: canonical_json_bytes(dev),
    }
    manifest = {
        "seed": DRAW_SEED,
        "quarterly_refresh_rule": QUARTERLY_REFRESH_RULE,
        "files": {
            name: {
                "sha256": sha256_bytes(raw),
                "count": len(json.loads(raw)["markets"]),
            }
            for name, raw in files.items()
        },
    }
    files[MANIFEST_PATH.name] = canonical_json_bytes(manifest)
    monkeypatch.setattr(
        exam, "PINNED_MANIFEST_SHA256", sha256_bytes(files[MANIFEST_PATH.name])
    )
    monkeypatch.setattr(
        exam, "PINNED_PILOT_IDS_SHA256", exam._digest(list(range(301, 351)))
    )
    return files


def _receipt(files, predict=fixture_predictions):
    return build_exam_receipt(files, predict, prediction_source="synthetic_fixture")


def test_fixture_receipt_replays_all_300_cases_and_is_stable(frozen_files):
    seen = []

    def predict(ids):
        seen.append(ids)
        return reversed(list(fixture_predictions(ids)))

    report = _receipt(frozen_files, predict)

    ids = tuple(str(i) for i in range(1, 301))
    assert seen == [ids] * 3
    assert report == _receipt(frozen_files)
    assert report["market_count"] == 300
    assert report["replays"] == 3
    assert report["status"] == "unscored"
    assert report["quarterly_refresh_rule"] == QUARTERLY_REFRESH_RULE
    assert report["input_sha256"] == {
        name: sha256_bytes(raw) for name, raw in frozen_files.items()
    }
    assert tuple(report["cases"]) == ids
    assert all(len(digest) == 64 for digest in report["cases"].values())
    assert "Port City" not in json.dumps(report)


def test_changed_file_fails_before_the_predictor_runs(frozen_files):
    frozen_files[SEALED_PATH.name] += b" "

    def predict(_ids):
        pytest.fail("The predictor ran before the input hashes passed")

    with pytest.raises(ValueError, match="Hash mismatch"):
        _receipt(frozen_files, predict)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda rows: rows[:-1], "Missing predictions for sealed markets"),
        (
            lambda rows: rows[:-1] + [{**rows[-1], "market_id": 301}],
            "outside the sealed set",
        ),
        (lambda rows: rows + [rows[0]], "Duplicate prediction"),
        (lambda rows: rows[:-1] + [{"market_id": 300}], "No CU fields"),
    ],
)
def test_incomplete_or_mixed_predictions_fail(frozen_files, change, error):
    with pytest.raises(ValueError, match=error):
        _receipt(frozen_files, lambda ids: change(list(fixture_predictions(ids))))


def test_development_overlap_fails_even_with_a_matching_hash(frozen_files, monkeypatch):
    sealed = json.loads(frozen_files[SEALED_PATH.name])
    sealed["markets"][0]["market_id"] = 301
    frozen_files[SEALED_PATH.name] = canonical_json_bytes(sealed)
    manifest = json.loads(frozen_files[MANIFEST_PATH.name])
    manifest["files"][SEALED_PATH.name]["sha256"] = sha256_bytes(
        frozen_files[SEALED_PATH.name]
    )
    frozen_files[MANIFEST_PATH.name] = canonical_json_bytes(manifest)
    monkeypatch.setattr(
        exam, "PINNED_MANIFEST_SHA256", sha256_bytes(frozen_files[MANIFEST_PATH.name])
    )

    with pytest.raises(ValueError, match="sets overlap"):
        _receipt(frozen_files)


def test_a_changed_prediction_fails_reproducibility(frozen_files):
    stakes = iter((1, 2, 1))

    def predict(ids):
        predictions = list(fixture_predictions(ids))
        predictions[0]["profile"]["stakes"] = next(stakes)
        return predictions

    with pytest.raises(ValueError, match="differ across the frozen exam replays"):
        _receipt(frozen_files, predict)


def _snapshots(files, predictor, dataset="sealed"):
    return exam.build_market_snapshot_receipt(
        files, predictor, dataset=dataset, prediction_source="synthetic_fixture"
    )


@pytest.mark.parametrize(
    ("dataset", "count", "first", "title"),
    [
        ("sealed", 300, 1, "Port City event 1"),
        ("development", 200, 301, "Lake Bluff event 301"),
    ],
)
def test_local_snapshot_is_isolated_and_replayed(
    frozen_files, dataset, count, first, title
):
    seen = []

    def predict(markets):
        assert len(markets) == count
        assert markets[0]["market_id"] == first
        assert markets[0]["title"] == title
        seen.append(tuple(row["market_id"] for row in markets))
        markets[0]["title"] = "scratch change"
        return fixture_predictions(tuple(str(row["market_id"]) for row in markets))

    assert _snapshots(frozen_files, predict, dataset) == _snapshots(
        frozen_files, predict, dataset
    )
    assert len(seen) == 2 * exam.REPLAY_COUNT
    assert all(ids == seen[0] for ids in seen)


@pytest.mark.parametrize("mode", ["changed-manifest", "changed-input", "relabel-pilot"])
def test_snapshot_verifies_manifest_inputs_and_pilot(frozen_files, monkeypatch, mode):
    if mode == "changed-manifest":
        frozen_files[MANIFEST_PATH.name] += b" "
        match = "pinned CU dataset manifest"
    elif mode == "changed-input":
        frozen_files[DEV_PATH.name] += b" "
        match = "Hash mismatch for cu_dev"
    else:
        payload = json.loads(frozen_files[DEV_PATH.name])
        payload["markets"][0]["draw_bucket"] = "reader_weighted"
        payload["markets"][50]["draw_bucket"] = "pilot_50"
        frozen_files[DEV_PATH.name] = canonical_json_bytes(payload)
        manifest = json.loads(frozen_files[MANIFEST_PATH.name])
        manifest["files"][DEV_PATH.name]["sha256"] = sha256_bytes(
            frozen_files[DEV_PATH.name]
        )
        frozen_files[MANIFEST_PATH.name] = canonical_json_bytes(manifest)
        monkeypatch.setattr(
            exam,
            "PINNED_MANIFEST_SHA256",
            sha256_bytes(frozen_files[MANIFEST_PATH.name]),
        )
        match = "pinned pilot market IDs"

    def predict(_markets):
        pytest.fail("The adapter ran before it verified the snapshot")

    with pytest.raises(ValueError, match=match):
        _snapshots(frozen_files, predict)


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda rows: rows[:-1], "Missing predictions for development markets"),
        (
            lambda rows: [*rows[:-1], {"market_id": 1, "topic": "sports"}],
            "outside the development set",
        ),
    ],
)
def test_snapshot_predictions_must_cover_exactly_one_split(frozen_files, edit, message):
    def predict(markets):
        rows = list(
            fixture_predictions(tuple(str(row["market_id"]) for row in markets))
        )
        return edit(rows)

    with pytest.raises(ValueError, match=message):
        _snapshots(frozen_files, predict, "development")


def test_missing_frozen_market_fails_after_rehash(frozen_files, monkeypatch):
    payload = json.loads(frozen_files[DEV_PATH.name])
    payload["markets"].pop()
    frozen_files[DEV_PATH.name] = canonical_json_bytes(payload)
    manifest = json.loads(frozen_files[MANIFEST_PATH.name])
    manifest["files"][DEV_PATH.name]["sha256"] = sha256_bytes(
        frozen_files[DEV_PATH.name]
    )
    frozen_files[MANIFEST_PATH.name] = canonical_json_bytes(manifest)
    monkeypatch.setattr(
        exam, "PINNED_MANIFEST_SHA256", sha256_bytes(frozen_files[MANIFEST_PATH.name])
    )

    def predict(_markets):
        pytest.fail("The adapter ran with a missing frozen market")

    with pytest.raises(
        ValueError, match="development set must have 200 unique markets"
    ):
        _snapshots(frozen_files, predict)


def test_model_free_replay_uses_only_the_development_snapshot(
    frozen_files, tmp_path, monkeypatch
):
    from scripts.run_cu_deterministic_development_13898 import run_development

    development = json.loads(frozen_files[DEV_PATH.name])
    development["markets"][0].update(
        title="Who wins the 2028 U.S. Senate general election?",
        status="open",
        outcomes=[
            {"name": "More than 20 votes", "prob": 0.99},
            {"name": "More than 30 votes", "prob": 0.51},
        ],
    )
    frozen_files[DEV_PATH.name] = canonical_json_bytes(development)
    manifest = json.loads(frozen_files[MANIFEST_PATH.name])
    manifest["files"][DEV_PATH.name]["sha256"] = sha256_bytes(
        frozen_files[DEV_PATH.name]
    )
    manifest_raw = canonical_json_bytes(manifest)
    monkeypatch.setattr(exam, "PINNED_MANIFEST_SHA256", sha256_bytes(manifest_raw))
    (tmp_path / MANIFEST_PATH.name).write_bytes(manifest_raw)
    (tmp_path / DEV_PATH.name).write_bytes(frozen_files[DEV_PATH.name])

    predictions, receipt = run_development(tmp_path)

    assert (predictions, receipt) == run_development(tmp_path)
    assert receipt["market_count"] == 200
    assert receipt["replays"] == exam.REPLAY_COUNT
    assert receipt["prediction_file_sha256"] == sha256_bytes(predictions)
    assert set(receipt["input_sha256"]) == {DEV_PATH.name, MANIFEST_PATH.name}
    assert json.loads(predictions)[0] == {
        "market_id": 301,
        "profile": {
            "junk_flags": ["ladder"],
            "liveness": "active",
            "event_date": "2028-11-07",
        },
    }
    assert json.loads(predictions)[1]["profile"] == {
        "junk_flags": [],
        "liveness": "unknown",
    }
