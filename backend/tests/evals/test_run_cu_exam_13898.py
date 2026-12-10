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
from scripts.run_cu_exam_13898 import build_exam_receipt, fixture_predictions


@pytest.fixture
def frozen_files():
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


def test_development_overlap_fails_even_with_a_matching_hash(frozen_files):
    sealed = json.loads(frozen_files[SEALED_PATH.name])
    sealed["markets"][0]["market_id"] = 301
    frozen_files[SEALED_PATH.name] = canonical_json_bytes(sealed)
    manifest = json.loads(frozen_files[MANIFEST_PATH.name])
    manifest["files"][SEALED_PATH.name]["sha256"] = sha256_bytes(
        frozen_files[SEALED_PATH.name]
    )
    frozen_files[MANIFEST_PATH.name] = canonical_json_bytes(manifest)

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
