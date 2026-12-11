import gzip
import json
from hashlib import sha256

import pytest

from scripts.audit_cu_unsealed_ladders_13898 import (
    MANIFEST,
    SEALED_NAME,
    scan_archive,
    sealed_exclusion_ids,
)


def _fixture_metadata():
    digest = "1" * 64
    manifest = json.dumps(
        {"seed": "test", "files": {SEALED_NAME: {"count": 300, "sha256": digest}}}
    ).encode()
    receipt = {
        "dataset": "sealed",
        "seed": "test",
        "market_count": 300,
        "input_sha256": {
            MANIFEST.name: sha256(manifest).hexdigest(),
            SEALED_NAME: digest,
        },
        "cases": {str(number): digest for number in range(1, 301)},
    }
    return json.dumps(receipt).encode(), manifest


def test_exclusions_are_taken_from_the_matching_fixture_metadata():
    receipt, manifest = _fixture_metadata()
    assert sealed_exclusion_ids(receipt, manifest) == set(range(1, 301))
    with pytest.raises(ValueError, match="sealed cohort"):
        sealed_exclusion_ids(receipt, manifest + b" ")


def test_exclusion_precedes_json_parse_and_scoring(tmp_path):
    archive = tmp_path / "test.jsonl.gz"
    market = {
        "market_id": 501,
        "name": "Will Bayward Grain close above ___?",
        "category": "economics",
        "options": ["$12", "$14"],
        "options_complete": False,
        "outcome_count": 4,
    }
    with gzip.open(archive, "wb") as stream:
        stream.write(b'{"market_id": 1, invalid after the ID\n')
        stream.write(json.dumps(market).encode() + b"\n")
    report = scan_archive(archive, {1})
    assert report["sealed_rows_excluded"] == 1
    assert report["rows_scanned"] == 1
    assert report["category_counts"]["economics"]["partial_flags"] == 1
    assert [row["market_id"] for row in report["sample"]] == [501]
