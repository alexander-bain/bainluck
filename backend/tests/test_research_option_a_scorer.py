"""Only invented cards and in-memory exports. No service or archive reads."""

import json
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import option_a_scorer as scorer

BATCH = "invented"
T = datetime(2001, 1, 2, tzinfo=UTC)


def at(seconds):
    return (T + timedelta(seconds=seconds)).isoformat()


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()


@pytest.fixture
def sample(monkeypatch):
    # Ten triples and ten pairs. Drop a *middle* triple, never the last block.
    items, rows, positive = {}, [], []
    for i in range(20):
        for arm in ("challenger", "baseline", "matched_control"):
            if arm == "matched_control" and i % 2:
                continue
            key = f"sample-{len(items)}"
            if i != 6:
                positive.append(key)
            items[key] = {
                "item_key": key,
                "arm": arm,
                "frozen_scores": {
                    "match_block": i,
                    "combination_rank_score": float(i),
                    "max_component": float(20 - i),
                },
            }
            answer = {
                "challenger": "great" if i < 10 else "keep",
                "baseline": "great" if i >= 15 else "dull",
                "matched_control": "drop" if i == 6 else "fix",
            }[arm]
            rows.append(
                {
                    "set": BATCH,
                    "draft_id": key,
                    "item_key": key,
                    "answer": answer,
                    "grader_hash": "grader:aa0000000000",
                    "provenance_verified": True,
                    "first_shown_at": at(1),
                    "first_answered_at": at(1),
                    "answered_at": at(2),
                }
            )
    body = {"is_historical_backfill": False, "items": items, "snapshot_id": "invented"}
    seal = sha256(encode(dict(batch_id=BATCH, **body))).hexdigest()
    body["manifest_sha256"] = seal
    manifest = dict(batch_id=BATCH, **body, frozen_at=at(0), provenance_verified=True)
    export = {
        "batch_id": BATCH,
        "count": 50,
        "rows": rows,
        "sealed_manifests": {BATCH: manifest},
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        z.writestr("private/seal_manifest.json", encode(body))
        z.writestr("blind/batch.json", encode({"batch_id": BATCH}))
    package = buffer.getvalue()
    monkeypatch.setattr(scorer, "PACKAGE", sha256(package).hexdigest())
    monkeypatch.setattr(scorer, "SEAL", seal)
    monkeypatch.setattr(
        scorer, "POSITIVE_POOL", sha256(encode(sorted(positive))).hexdigest()
    )
    monkeypatch.setattr(scorer, "FROZEN", at(0))
    return package, export


def test_whole_block_sensitivity_matched_controls_and_sign_test(sample):
    package, export = sample
    result = scorer.score(package, encode(export))
    primary = result["primary_all"]
    positive = result["sensitivity_positive_volume"]
    assert (primary["blocks"], positive["blocks"]) == (20, 19)
    assert primary["arms"]["challenger"]["great"] == 10
    assert primary["arms"]["challenger"]["plain_keep"] == 10
    assert primary["arms"]["baseline"]["great_rate"] == 0.25
    assert primary["arms"]["baseline"]["great_given_great_or_keep"] == 1
    assert primary["arms"]["matched_control"]["great_given_great_or_keep"] is None
    pair = primary["paired"]["challenger_minus_baseline"]
    assert [pair[x] for x in ("wins", "losses", "ties", "great_rate_delta")] == [
        10,
        5,
        5,
        0.25,
    ]
    assert pair["exact_sign_p_two_sided"] == 2 * 4944 / 2**15
    assert pair["delta_ci95"][0] < 0 < pair["great_rate_delta"] < pair["delta_ci95"][1]
    assert (
        primary["paired"]["challenger_minus_matched_control"]["great_rate_delta"] == 0.5
    )
    assert (
        primary["paired"]["baseline_minus_matched_control"]["great_rate_delta"] == 0.2
    )
    assert positive["paired"]["challenger_minus_matched_control"]["blocks"] == 9
    assert (
        positive["paired"]["challenger_minus_matched_control"]["great_rate_delta"]
        == 4 / 9
    )
    assert positive["arms"]["challenger"]["great_rate"] == 9 / 19
    assert positive["arms"]["baseline"]["great_rate"] == 5 / 19
    assert positive["arms"]["matched_control"]["n"] == 9
    assert positive["paired"]["challenger_minus_baseline"]["great_rate_delta"] == 4 / 19
    assert {x["n"] for x in positive["same_pool_ranking"].values()} == {47}
    # Five upper Great scores win 35 comparisons and tie 5 of 150.
    assert (
        primary["same_pool_ranking"]["combination_rank_score"]["great_vs_keep_accuracy"]
        == (35 + 5 * 0.5) / 150
    )
    export["rows"].reverse()
    assert scorer.score(package, encode(export)) == result


def test_ties_undefined_ratios_and_exact_bounds(sample):
    package, export = sample
    for row in export["rows"]:
        row["answer"] = "dull"
    v = scorer.score(package, encode(export))["primary_all"]
    assert v["same_pool_ranking"]["max_component"]["great_auc"] is None
    pair = v["paired"]["challenger_minus_baseline"]
    assert pair["ties"] == 20 and pair["exact_sign_p_two_sided"] == 1
    assert pair["delta_ci95"][0] < 0 < pair["delta_ci95"][1]
    assert v["arms"]["baseline"]["great_rate_ci95"] == pytest.approx(
        [0, 1 - 0.025 ** (1 / 20)]
    )
    assert scorer._interval(20, 20) == pytest.approx([0.025 ** (1 / 20), 1])
    assert scorer._interval(5, 10) == pytest.approx([0.187086, 0.812914], abs=1e-6)
    assert scorer._interval(0, 0) is None


def test_discordant_keep_and_score_ties():
    blocks = [{"left": "a", "right": "b"}, {"left": "c", "right": "d"}]
    grades = {"a": "great", "b": "keep", "c": "keep", "d": "great"}
    pair = scorer._paired(blocks, grades, "left", "right")
    assert pair["great_vs_keep"] == pair["keep_vs_great"] == 1
    rank = scorer._ranking(dict.fromkeys(grades, 0.4), grades)
    assert rank["great_auc"] == rank["great_vs_keep_accuracy"] == 0.5
    assert rank["great_at_20"] == 2


def test_timestamp_offsets_equivalent_and_no_answer_time_backfill(sample):
    package, export = sample
    result = scorer.score(package, encode(export))
    export["rows"][0]["first_shown_at"] = "2001-01-01T19:00:01-05:00"
    assert scorer.score(package, encode(export)) == result
    del export["rows"][0]["first_answered_at"]
    with pytest.raises(scorer.Refusal):
        scorer.score(package, encode(export))


@pytest.mark.parametrize(
    "patch",
    [
        {"answer": "both_great"},
        {"answer": None},
        {"answer": True},
        {"answer": "prefer_a"},
        {"provenance_verified": 1},
        {"provenance_verified": False},
        {"grader_hash": ""},
        {"grader_hash": "grader:bb0000000000"},
        {"draft_id": "different"},
        {"set": "wrong"},
        {"item_key": "unknown", "draft_id": "unknown"},
        {"first_shown_at": None},
        {"first_shown_at": at(0)},
        {"first_shown_at": at(-1)},
        {"first_shown_at": at(2)},
        {"first_shown_at": "2001-01-02T00:00:00.100"},
        {"first_answered_at": at(0)},
        {"first_answered_at": None},
        {"answered_at": at(0)},
        {"first_shown_at": "2001-02-30T00:00:01Z"},
    ],
)
def test_refuse_row_defects(sample, patch):
    package, export = sample
    export["rows"][0].update(patch)
    with pytest.raises(scorer.Refusal):
        scorer.score(package, encode(export))


@pytest.mark.parametrize(
    "problem",
    [
        "zip",
        "empty",
        "short",
        "repeat",
        "count",
        "wrong_pool",
        "wrong_batch",
        "manifest",
        "historical",
        "backdate",
        "no_verified",
        "seal",
        "nested_score",
        "extra_key",
        "arena",
        "count_only",
        "duplicate_json",
        "batch_only",
        "malformed",
    ],
)
def test_no_partial_or_conflicting_inputs(sample, problem, monkeypatch):
    package, export = sample
    m = export["sealed_manifests"][BATCH]
    raw = None
    match problem:
        case "zip":
            package += b"changed"
        case "empty":
            export["rows"].clear()
        case "short":
            export["rows"].pop()
        case "repeat":
            export["rows"][1] = export["rows"][0]
        case "count":
            export["count"] = 49
        case "wrong_pool":
            monkeypatch.setattr(scorer, "POSITIVE_POOL", "0" * 64)
        case "wrong_batch":
            export["batch_id"] = "foreign"
        case "manifest":
            del export["sealed_manifests"]
        case "historical":
            m["is_historical_backfill"] = True
        case "backdate":
            m["frozen_at"] = at(-100)
        case "no_verified":
            m["provenance_verified"] = False
        case "seal":
            m["manifest_sha256"] = "0" * 64
        case "nested_score":
            m["items"]["sample-2"]["frozen_scores"]["match_block"] = 3
        case "extra_key":
            m["items"]["extra"] = {}
        case "arena":
            export["arena_rows"] = [{}]
        case "count_only":
            export["arena_count"] = 1
        case "duplicate_json":
            raw = b'{"count":50,' + encode(export)[1:]
        case "batch_only":
            export["sealed_manifests"]["extra"] = m
        case "malformed":
            raw = b"[]"
    with pytest.raises(scorer.Refusal):
        scorer.score(package, raw or encode(export))


def test_command_returns_only_aggregates(sample, tmp_path, capsys, monkeypatch):
    package, export = sample
    archive, answers = tmp_path / "confidential.zip", tmp_path / "confidential.json"
    archive.write_bytes(package)
    args = ["offline", str(archive), str(answers)]
    monkeypatch.setattr(sys, "argv", args)
    answers.write_bytes(encode(export))
    assert scorer.main() == 0
    table = capsys.readouterr().out
    assert "All blocks" in table and "Positive-volume blocks" in table
    args.append("--json")
    assert scorer.main() == 0
    payload = capsys.readouterr().out
    assert json.loads(payload)["primary_all"]["blocks"] == 20
    assert json.loads(payload)["scope"] in table
    assert "current saved responses" in table.lower()
    assert "may include edits" in table
    assert json.loads(payload)["first_responses_verified"] is False
    assert json.loads(payload)["blind_eligibility_verified"] is False
    export["rows"][0]["answer"] = "private-invalid"
    answers.write_bytes(encode(export))
    assert scorer.main() == 2
    failure = capsys.readouterr()
    assert failure.out == "" and failure.err
    for text in ("private-invalid", "confidential", BATCH, "grader:aa", "sample-"):
        assert text not in table + payload + failure.err


@pytest.mark.parametrize("retained", [True, False])
@pytest.mark.parametrize("advance_edit_time", [True, False])
def test_saved_revision_does_not_prove_first_responses(
    sample, retained, advance_edit_time
):
    package, export = sample
    # Classic can replace a grade without advancing either answer timestamp.
    # Start with tied arms, then revise a single challenger in a known block.
    for row in export["rows"]:
        row.update(answer="keep", answered_at=row["first_answered_at"])
    initial = scorer.score(package, encode(export))
    items = export["sealed_manifests"][BATCH]["items"]
    block = 0 if retained else 6
    (target,) = [
        row
        for row in export["rows"]
        if items[row["item_key"]]["arm"] == "challenger"
        and items[row["item_key"]]["frozen_scores"]["match_block"] == block
    ]
    target["answer"] = "great"
    if advance_edit_time:
        target["answered_at"] = at(301)
    export["rows"].reverse()
    revised = scorer.score(package, encode(export))

    for view, delta in (
        ("primary_all", 1 / 20),
        ("sensitivity_positive_volume", 1 / 19 if retained else 0),
    ):
        comparison = "challenger_minus_baseline"
        assert initial[view]["paired"][comparison]["great_rate_delta"] == 0
        assert revised[view]["paired"][comparison]["great_rate_delta"] == delta
    for result in (initial, revised):
        assert result["response_basis"] == "current_saved_responses"
        assert result["may_include_edits"] is True
        assert result["first_responses_verified"] is False
        assert result["blind_eligibility_verified"] is False
        assert "current saved responses" in result["scope"].lower()
        assert "may include edits" in result["scope"]
        assert scorer.table(result).startswith(result["scope"])
