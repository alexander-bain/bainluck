"""Practice-only January staging, guard controls and aggregate reporting."""

from __future__ import annotations

import json
import stat
from copy import deepcopy

import pytest

from app.utils import derived_cu_review as review
from scripts import january_cu_quality as quality
from scripts import stage_january_derived_cu as jan


@pytest.fixture(scope="module")
def replay():
    catalog = jan.staging.load_catalog()
    batch, chosen = jan._january(catalog)
    prior, baseline = jan._first_rehearsal(catalog)
    return batch, chosen, prior, baseline


def test_complete_balanced_replay_and_private_output(tmp_path, capsys, replay):
    target = tmp_path / "practice.json"
    jan.main([])
    assert not target.exists()
    report = json.loads(capsys.readouterr().out)
    assert report["period"] == "2027-01"
    assert report["faults"] == {}
    assert report["checks"] == {
        "cards_checked": 30,
        "banned_language": 0,
        "off_brand": 0,
        "spoilers": 0,
    }
    assert report["kinds"] == {"cross_world_duel": 15, "group_by_fact": 15}
    assert report["worlds"].keys() == {
        "oscars",
        "pga",
        "playoffs",
        "super_bowl",
        "tech",
    }
    assert report["inbox"] == {"reopened": 30, "previous_reopened": 30}
    assert report["duel_gap_range_pp"] == [7, 12]
    assert report["max_unknown_mass"] == 0
    assert report["novelty"]["unique_claims"] == 45
    assert report["novelty"]["distinct_duel_hooks"] >= 12
    assert report["novelty"]["baseline"] == 30
    assert sum(report["worlds"].values()) == 45
    jan.main(["--output", str(target)])
    output = capsys.readouterr()
    assert json.loads(output.out) == report
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    batch = json.loads(target.read_text())
    assert batch == replay[0]
    assert all(d["draft_id"].startswith("practice:") for d in batch["drafts"])
    for draft in batch["drafts"]:
        card = draft["card"]
        assert card["date_line"] == quality.STAMP
        assert "2027" in card["date_line"] and "Practice" in card["date_line"]
        assert set(card) <= {
            "source",
            "prompt_text",
            "sub_text",
            "category",
            "date_line",
            "layout",
            "preview_rows",
        }
        assert all(set(r) == {"label"} for r in card.get("preview_rows", []))
        for value in (draft["draft_id"], card["prompt_text"], card["sub_text"]):
            assert value not in output.out + output.err
    with pytest.raises(SystemExit) as stop:
        jan.main(["--output", str(target)])
    assert stop.value.code == 2
    assert json.loads(target.read_text()) == batch


def test_evidence_and_cross_world_constraints(replay):
    _, chosen, _, _ = replay
    entities = {e["seed_id"]: e for e in jan.staging.load_catalog().values()}
    pairs = []
    for entry in chosen:
        if entry["card_kind"] == review.DUEL:
            a, b = entry["side_a"], entry["side_b"]
            pairs.append((a["seed_id"], b["seed_id"]))
            assert entities[a["seed_id"]]["domain"] != entities[b["seed_id"]]["domain"]
            for side in (a, b):
                record = entities[side["seed_id"]]["verified_facts"][entry["fact_key"]]
                assert (
                    side["citation"] == record
                    and record["value"] == entry["fact_value"]
                )
            assert 3 <= abs(a["percent"] - b["percent"]) <= 25
        else:
            f = entry["formula"]
            meta = f["entity_metadata_by_outcome_id"]
            assert len(meta) == 3
            assert {
                int(oid)
                for oid, e in meta.items()
                if entities[e["seed_id"]]["verified_facts"][f["fact_key"]]["value"]
                == f["target_value"]
            } == set(f["matched_outcome_ids"])
            assert len(f["matched_outcome_ids"]) == 2
    assert len(set(sum(pairs, ()))) == 30


@pytest.mark.parametrize(
    ("side", "text", "fault"),
    [
        ("prompt_text", "The forecast puts it at 77%.", "spoiler"),
        ("sub_text", "This line has juice.", "banned_language"),
        ("choice_a", "A fictional tsunami warning", "off_brand"),
        ("choice_b", "The favorite wins", "spoiler"),
        ("wrapper", "Which outcome is guaranteed?", "duel_shape"),
    ],
)
def test_catches_dirty_final_copy_including_each_duel_side(replay, side, text, fault):
    batch, chosen, prior, baseline = deepcopy(replay)
    if side.startswith("choice"):
        batch["drafts"][1]["card"]["preview_rows"][int(side == "choice_b")]["label"] = (
            text
        )
    elif side == "wrapper":
        batch["drafts"][1]["card"]["prompt_text"] = text
    else:
        batch["drafts"][0]["card"][side] = text
    report = quality.quality_report(batch, chosen, prior, baseline)
    assert report["faults"][fault] == 1
    assert text not in json.dumps(report)


def test_repeat_detection_ignores_price_ids_order_and_punctuation(replay):
    batch, chosen, prior, baseline = deepcopy(replay)
    current = next(c for c in chosen if c["card_kind"] == review.DUEL)
    earlier = next(c for c in baseline if c["card_kind"] == review.DUEL)
    for left, right in (("side_a", "side_b"), ("side_b", "side_a")):
        current[left]["seed_id"] = earlier[right]["seed_id"]
    labels = next(
        row["card"]["preview_rows"]
        for row in prior["drafts"]
        if row["card"].get("preview_rows")
    )
    batch["drafts"][1]["card"]["preview_rows"] = [
        {"label": "2027 " + r["label"].upper() + "!"} for r in reversed(labels)
    ]
    batch["drafts"][2]["card"]["prompt_text"] = batch["drafts"][0]["card"][
        "prompt_text"
    ]
    chosen[2]["market_id"] = chosen[0]["market_id"]
    faults = quality.quality_report(batch, chosen, prior, baseline)["faults"]
    assert faults["prior_sets"] == 1 and faults["prior_claims"] == 2
    assert faults["reused_markets"] == 1 and faults["repeated_claims"] == 1


def test_no_artifact_for_failed_guard_or_changed_private_fields(
    replay, monkeypatch, capsys, tmp_path
):
    batch, chosen, _, _ = deepcopy(replay)
    batch["drafts"][0]["card"]["answer"] = 1
    chosen[0]["unknown_mass"] = 0.02
    chosen[1]["gap_rp"] = 27
    monkeypatch.setattr(jan, "_january", lambda _: (batch, chosen))
    path = tmp_path / "disabled.json"
    with pytest.raises(SystemExit) as stop:
        jan.main(["--output", str(path)])
    assert stop.value.code == 1 and not path.exists()
    report = json.loads(capsys.readouterr().out)
    assert {"unknown_mass", "duel_gap", "preview_drift"} <= report["faults"].keys()
    assert "inbox" not in report


def test_unverified_bridge_cannot_be_replaced_by_another_entrant():
    catalog = jan.staging.load_catalog()
    entities = {e["seed_id"]: e for e in catalog.values()}
    duel = jan.DUELS[0]
    entities[duel[0].entrants[0]]["verified_facts"] = {}
    with pytest.raises(ValueError, match="missing_duel"):
        jan._duel(0, duel, jan.DUEL_QUOTES[0], entities, catalog)


def test_replay_fails_closed_on_first_batch_drift(monkeypatch):
    original = jan.synthetic_markets
    monkeypatch.setattr(jan, "synthetic_markets", lambda catalog: original(catalog)[1:])
    with pytest.raises(ValueError, match="baseline_drift"):
        jan._first_rehearsal(jan.staging.load_catalog())


def test_no_file_on_reopen_failure(monkeypatch, tmp_path, capsys):
    async def failed(*_):
        raise ValueError("private diagnostic")

    monkeypatch.setattr(jan, "verify_reopen", failed)
    target = tmp_path / "disabled.json"
    with pytest.raises(SystemExit) as stop:
        jan.main(["--output", str(target)])
    assert stop.value.code == 2
    out = capsys.readouterr()
    assert not out.out and json.loads(out.err) == {"error": "invalid_fixture_or_reopen"}
    assert not target.exists()
