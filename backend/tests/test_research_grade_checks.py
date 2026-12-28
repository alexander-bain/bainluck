"""Synthetic import invariants only. No catalog, secrets or network required."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.research_loop.grade_checks import (
    Judgment,
    eligible_judgments,
    eligible_refit_judgments,
)
from tools.research_loop.reconcile import (
    _comparison_fields,
    _export_rows,
    _outside_fields,
    _verified_founder,
    reconcile_all_grades,
)
from tools.research_loop.schema import init_warehouse
from tools.research_loop.single_engine import MarketItem, load_training_dataset


@pytest.fixture
def atoms() -> dict[str, MarketItem]:
    result = {}
    for fold, aid in enumerate(("one", "two")):
        item = MarketItem(
            atom_id=aid,
            source="fixture",
            external_id=aid,
            raw_title=f"Fixture {aid}",
            canonical_proposition=f"Fixture {aid}",
            story_cluster_id=f"story-{aid}",
            cv_fold=fold,
            resolution_date="2026-06-20T15:00:00Z",
            market_id=fold + 1,
            snapshot_id="snapshot",
            snapshot_exported_at="2026-06-15T00:00:00Z",
        )
        result[aid] = item
    return result


def _row(*, pair: bool = False, **changes: object) -> Judgment:
    left, right = ["one"], ["two"] if pair else []
    shown = (
        {
            "kind": "market",
            "left": ["Fixture one"],
            "right": ["Fixture two"],
            "left_keys": ["fun:fixture:one"],
            "right_keys": ["fun:fixture:two"],
        }
        if pair
        else {"title": "Fixture one"}
    )
    row = {
        "grader_id": "fixture-a",
        "judgment_uid": "u",
        "is_founder": 1,
        "graded_at": "2026-06-16T00:00:00Z",
        "as_of_snapshot_id": "snapshot",
        "surface": "label_fun_choice" if pair else "label_triage",
        "slate_id": "test",
        "population_regime": "comparisons_861_market" if pair else "fixture",
        "source_file": "fixture.json",
        "judgment_type": "pairwise_pref" if pair else "ordinal_5",
        "target_kind": "single_atom",
        "item_key": "choice-test" if pair else "fun:fixture:one",
        "raw_grade": "shareable",
        "canonical_grade": "left" if pair else "keep",
        "ordinal_target": None if pair else 1,
        "atom_ids_json": json.dumps(left),
        "right_atom_ids_json": json.dumps(right) if pair else None,
        "shown_text_json": json.dumps(shown),
        "story_cluster_id": "story-one",
        "cv_fold": 0,
        "is_sealed_eval": 0,
        "is_repeat_swap": 0,
        "retrospective_cv_only": 1,
        "sample_weight": 1.0,
    }
    return {**row, **changes}, left, right


def test_exactly_one_grader(atoms: dict[str, MarketItem]) -> None:
    a, b = _row(), _row(grader_id="fixture-b")
    with pytest.raises(ValueError, match="grader_id") as err:
        eligible_judgments([a, b], atoms)
    assert "fixture" not in str(err.value)
    assert eligible_judgments([a, b], atoms, grader_id="fixture-b") == [b]


def test_first_eligible_utc_with_conflicts(atoms: dict[str, MarketItem]) -> None:
    rejected = Counter()
    first = _row(graded_at="2026-06-16T02:00:00+04:00", judgment_uid="z")
    later = _row(item_key="market:1", market_ids_json="[1]")
    before = _row(graded_at="2026-06-15T01:00:00+02:00")
    assert eligible_judgments(
        [before, later, first], atoms, rejection_counts=rejected
    ) == [first]
    assert rejected == {"duplicate": 1, "mismatched_or_future_snapshot": 1}
    # In the same set the later grade is a correction (test_a_corrected_grade_trains_once).
    conflict = _row(
        slate_id="another", raw_grade="dull", canonical_grade="dull", ordinal_target=0
    )
    assert not eligible_judgments([first, conflict], atoms)


@pytest.mark.parametrize(
    "changes",
    [
        {"surface": "label_claim"},
        {"slate_id": "label-claim-test"},
        {"slate_id": "label-outside-test-100-v1"},
        {"is_founder": "1"},
        {"target_kind": "combination"},
        {"population_regime": "practice_852_ideas"},
        {"is_founder": 0},
        {"is_repeat_swap": 1},
        {"is_sealed_eval": 1},
        {"retrospective_cv_only": 0},
        {"sample_weight": float("nan")},
        {"sampling_propensity": 0},
        {"graded_at": "2026-06-16"},
        {"graded_at": "2026-06-20T15:00:00Z"},
        {"as_of_snapshot_id": "other"},
        {"grader_id": "unknown"},
        {"raw_grade": "unknown"},
        {"ordinal_target": 2},
        {"story_cluster_id": "wrong"},
        {"cv_fold": 3},
        {"item_key": "fun:fixture:two"},
        {"market_ids_json": "[2]"},
        {"atom_ids_json": '["one",null]'},
        {"right_atom_ids_json": "malformed"},
        {"shown_text_json": '{"title":"Fixture One"}'},
        {"shown_text_json": '{"title":"unbound","title":"Fixture one"}'},
        {"shown_text_json": '{"title":"Fixture one","right":["Fixture two"]}'},
    ],
)
def test_ineligible_single(atoms: dict[str, MarketItem], changes: dict) -> None:
    assert not eligible_judgments([_row(**changes)], atoms)


@pytest.mark.parametrize(
    "field,value",
    [
        ("is_sealed_eval", 1),
        ("snapshot_id", "other"),
        ("snapshot_exported_at", "2026-06-18T00:00:00Z"),
        ("atom_kind", "field_outcome_leg"),
        ("taste_valid", 0),
        ("book_valid", 0),
        ("cv_fold", None),
        ("raw_title", "Changed"),
        ("external_id", "changed"),
    ],
)
def test_preference_requires_both_sides(
    atoms: dict[str, MarketItem], field: str, value: object
) -> None:
    setattr(atoms["two"], field, value)
    assert not eligible_judgments([_row(pair=True)], atoms)


def test_pair_roles_and_encoding(atoms: dict[str, MarketItem]) -> None:
    db = _row(pair=True, raw_grade="neither", canonical_grade="both")
    assert eligible_judgments([db], atoms) == [db]
    row = db[0]
    row["canonical_grade"] = "neither"
    assert not eligible_judgments([db], atoms)
    row["population_regime"] = "inbox"
    assert not eligible_judgments([db], atoms)
    shown = json.loads(row["shown_text_json"])
    shown["grade_encoding"] = "canonical"
    row["shown_text_json"] = json.dumps(shown)
    assert eligible_judgments([db], atoms) == [db]
    shown["left_keys"], shown["right_keys"] = shown["right_keys"], shown["left_keys"]
    row["shown_text_json"] = json.dumps(shown)
    assert not eligible_judgments([db], atoms)


def test_unmarked_reverse_does_not_double_count(atoms: dict[str, MarketItem]) -> None:
    first = _row(pair=True)
    swapped, _, _ = _row(
        pair=True,
        judgment_uid="v",
        item_key="choice-reverse",
        raw_grade="interesting",
        canonical_grade="right",
        story_cluster_id="story-two",
        cv_fold=1,
        atom_ids_json='["two"]',
        right_atom_ids_json='["one"]',
    )
    shown = json.loads(swapped["shown_text_json"])
    for key in ("", "_keys"):
        shown["left" + key], shown["right" + key] = (
            shown["right" + key],
            shown["left" + key],
        )
    swapped["shown_text_json"] = json.dumps(shown)
    reverse = (swapped, ["two"], ["one"])
    assert eligible_judgments([reverse], atoms) == [reverse]
    assert eligible_judgments([reverse, first], atoms) == [first]
    swapped.update(raw_grade="shareable", canonical_grade="left")
    assert not eligible_judgments([first, reverse], atoms)


def test_refit_only_after_locked_evaluation(atoms: dict[str, MarketItem]) -> None:
    entry = _row(
        source_file="prospective",
        retrospective_cv_only=0,
        population_regime="prospective_v1_1",
        surface="label_private_draft",
        item_key="one",
        shown_text_json='{"prompt":"Fixture one","context_line":""}',
        sampling_propensity=0.5,
    )
    assert not eligible_judgments([entry], atoms)
    assert not eligible_refit_judgments(
        [entry], atoms, grader_id="fixture-a", assigned_uids=set()
    )
    assert eligible_refit_judgments(
        [entry, _row()], atoms, grader_id="fixture-a", assigned_uids={"u"}
    ) == [entry]
    entry[0]["shown_text_json"] = '{"prompt":"Fixture two"}'
    assert not eligible_refit_judgments(
        [entry], atoms, grader_id="fixture-a", assigned_uids={"u"}
    )


def test_legacy_expert_requires_selected_owner() -> None:
    export = {"expert": True, "grader_id": "fixture-a"}
    assert not _verified_founder(export, None)
    assert not _verified_founder(export, "fixture-b")
    assert _verified_founder(export, "fixture-a")
    assert _verified_founder({**export, "is_founder": True}, None)
    assert not _verified_founder({**export, "is_founder": False}, "fixture-a")
    assert not _verified_founder({**export, "grader": "fixture-b"}, "fixture-a")


def _comparison() -> dict:
    return {
        "surface": "label_fun_choice",
        "slate_id": "label-fun-choice-v1",
        "grader_id": "fixture-a",
        "item_key": "choice-test",
        "expert": True,
        "position": 1,
        "raw_grade": "interesting",
        "grade": "right",
        "graded_at": "2026-06-16T10:00:00Z",
        "shown": {
            "item_key": "choice-test",
            "kind": "compare_pair",
            "position": 1,
            "comparison": {
                "kind": "market",
                "left_keys": ["fun:fixture:one"],
                "right_keys": ["fun:fixture:two"],
                "repeat_of": None,
            },
            "card": {
                "comparison_kind": "market",
                "card_a": {
                    "label": "Left",
                    "title": "Fixture one",
                    "titles": ["Fixture one"],
                },
                "card_b": {
                    "label": "Right",
                    "title": "Fixture two",
                    "titles": ["Fixture two"],
                },
            },
        },
    }


def test_warehouse_replay_preserves_assignments_and_snapshots(
    tmp_path: Path, atoms: dict[str, MarketItem]
) -> None:
    db = tmp_path / "fixture.sqlite"
    conn = init_warehouse(db)
    with conn:
        for key, day in [("snapshot", "15"), ("future", "17")]:
            conn.execute(
                "INSERT INTO catalog_snapshots VALUES(?,?,?,?,?,?)",
                (key, f"2026-06-{day}T00:00:00+00:00", "fixture", 2, 0, None),
            )
        for aid, item in atoms.items():
            conn.execute(
                """INSERT INTO market_atoms(
                    atom_id, market_id, snapshot_id, source, external_id, atom_kind, raw_title,
                    canonical_proposition, book_valid, taste_valid, twin_equivalence_id,
                    entailment_group_id, story_cluster_id, cv_fold
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    aid,
                    item.market_id,
                    "snapshot",
                    "fixture",
                    aid,
                    "binary_market",
                    item.raw_title,
                    item.raw_title,
                    1,
                    1,
                    aid,
                    aid,
                    item.story_cluster_id,
                    item.cv_fold,
                ),
            )
    single = {
        "grader": "fixture-a",
        "expert": True,
        "surface": "label_triage",
        "graded_at": "2026-06-16T05:00:00Z",
        "slate_id": "test",
        "item_key": "fun:fixture:one",
        "position": 1,
        "grade": "keep",
        "served_card": {
            "item_key": "fun:fixture:one",
            "kind": "keep_fix_drop",
            "position": 1,
            "card": {"title": "Fixture one"},
        },
    }
    inputs = tmp_path / "fixture.json"

    def ingest(rows: list[dict], source: str) -> dict:
        inputs.write_text(
            json.dumps(
                {
                    "grades": rows,
                    "count": len(rows),
                    "total": len(rows),
                    "offset": 0,
                    "limit": len(rows),
                    "has_more": False,
                }
            ),
            encoding="utf-8",
        )
        return reconcile_all_grades(
            db,
            tmp_path / "empty.sqlite",
            sources_config={source: inputs},
            founder_id="fixture-a",
        )

    try:
        for _ in range(2):
            ingest([single], "ranking_grades")
            ingest([_comparison()], "comparisons_861")
        observed = conn.execute(
            "SELECT as_of_snapshot_id FROM unified_judgments"
        ).fetchall()
        assert [r[0] for r in observed] == ["snapshot", "snapshot"]
        dataset = load_training_dataset(conn)
        assert [item.canonical_grade for item in dataset["items"]] == ["keep"]
        assert [pair.winner.atom_id for pair in dataset["pairs"]] == ["two"]
        mismatch = _comparison()
        mismatch["grade"] = "left"
        with pytest.raises(ValueError, match="Raw and canonical"):
            ingest([mismatch], "comparisons_861")
        assert len(load_training_dataset(conn)["pairs"]) == 1
        other = dict(_comparison(), grader_id="fixture-b")
        result = ingest([_comparison(), other], "comparisons_861")
        assert result["comparisons"]["repeat_swaps"] == 0
        assert (
            conn.execute(
                "SELECT COUNT(DISTINCT grader_id) FROM unified_judgments WHERE surface='label_fun_choice'"
            ).fetchone()[0]
            == 2
        )
        ingest([single, {**single, "grade": "dull"}], "ranking_grades")
        assert not load_training_dataset(conn)["items"]
    finally:
        conn.close()


def test_export_does_not_redecode_neither() -> None:
    raw = _comparison()
    raw.update(raw_grade="neither", grade="both")
    decoded = _comparison_fields(raw)
    assert decoded and decoded["canonical_grade"] == "both"
    del raw["raw_grade"]
    raw["grade"] = "neither"
    exported = _comparison_fields(raw)
    assert exported and exported["canonical_grade"] == "neither"
    raw["shown"]["card"]["card_a"]["label"] = "Right"
    assert _comparison_fields(raw) is None


def test_wrong_position_or_missing_assignment_rejected() -> None:
    record = _comparison()
    record["shown"]["position"] = 2
    assert _comparison_fields(record) is None
    record = _comparison()
    del record["shown"]["comparison"]
    assert _comparison_fields(record) is None


@pytest.mark.parametrize(
    "change",
    [
        {"count": 2},
        {"total": 2},
        {"offset": 1},
        {"limit": 0},
        {"has_more": True},
        {"has_more": 0},
        {"offset": False},
    ],
)
def test_partial_861_export_refused(change: dict) -> None:
    doc = {
        "count": 1,
        "total": 1,
        "limit": 1,
        "offset": 0,
        "has_more": False,
        "grades": [_comparison()],
    }
    with pytest.raises(ValueError, match="export"):
        _export_rows({**doc, **change}, "grades", require_page=True)


def test_four_interleaved_kinds_keep_all_fourteen_answers(tmp_path: Path) -> None:
    from app.utils.outside_test_set import OUTSIDE_KIND_TO_DB

    answers = [
        (kind, grade, raw)
        for kind, slots in OUTSIDE_KIND_TO_DB.items()
        for grade, raw in slots.items()
    ]
    answers = sorted(
        answers, key=lambda item: list(OUTSIDE_KIND_TO_DB[item[0]]).index(item[1])
    )
    assert len(answers) == 14
    rows = []
    for idx, (kind, grade, raw) in enumerate(answers):
        rec = {
            "set": "label-outside-test-100-v1",
            "kind": kind,
            "item_key": f"mixed-{idx}",
            "grader": "fixture",
            "time": "2026-06-16T00:00:00Z",
            "answer": grade,
        }
        assert _outside_fields({**rec, "raw_grade": raw})["canonical_grade"] == grade
        rows.append(rec)
    answers_file = tmp_path / "mixed.json"
    answers_file.write_text(
        json.dumps({"count": len(rows), "rows": rows}), encoding="utf-8"
    )
    db = tmp_path / "fixture.sqlite"
    reconcile_all_grades(
        db, tmp_path / "empty.sqlite", sources_config={"answers_export": answers_file}
    )
    conn = init_warehouse(db)
    try:
        actual = conn.execute(
            "SELECT shown_wording_style,canonical_grade FROM unified_judgments ORDER BY rowid"
        ).fetchall()
        assert [tuple(r) for r in actual] == [
            (kind, grade) for kind, grade, _ in answers
        ]
        assert not load_training_dataset(conn)["items"]
    finally:
        conn.close()


def test_member_omission_is_not_a_preference_or_a_grade() -> None:
    row = _comparison()
    shown = row["shown"]
    shown["card"]["comparison_kind"] = "presentation"
    shown["comparison"].update(
        kind="presentation",
        right_keys=["fun:fixture:one", "fun:fixture:two", "fun:fixture:three"],
    )
    shown["card"]["card_b"].update(
        titles=["Fixture one", "Fixture two", "Fixture three"]
    )
    row["detail"] = {"comparison_omit": 2}
    fields = _comparison_fields(row)
    assert fields and fields["judgment_type"] == "group_vs_single"
    assert fields["canonical_grade"] == "right"
    assert fields["shown_text"]["omitted_member_key"] == "fun:fixture:two"
    shown["comparison"]["comparison_omit"] = 3
    assert _comparison_fields(row) is None


@pytest.mark.parametrize("bad", ["true", 1, {}, []])
def test_no_truthy_signers(bad: object) -> None:
    row = {"grader": "fixture"}
    assert not _verified_founder({**row, "is_founder": bad}, "fixture")
    assert not _verified_founder({**row, "expert": bad}, "fixture")


def test_claim_slot_is_never_a_taste_answer(tmp_path: Path) -> None:
    row = {
        "slate_id": "label-claim-test",
        "surface": "label_claim",
        "item_key": "claim:fixture",
        "grader_id": "fixture",
        "is_founder": True,
        "raw_grade": "neither",
        "grade": "false",
    }
    src = tmp_path / "fixture.json"
    src.write_text(json.dumps({"grades": [row]}), encoding="utf-8")
    db = tmp_path / "fixture.sqlite"
    result = reconcile_all_grades(
        db, tmp_path / "none", sources_config={"ranking_grades": src}
    )
    assert result["claim_truth_excluded_rows"] == 1
    assert result["grade_distribution"] == {}
    conn = init_warehouse(db)
    try:
        record = conn.execute(
            "SELECT canonical_grade, judgment_type, ordinal_target FROM unified_judgments"
        ).fetchone()
        assert tuple(record) == ("false", "claim_truth_excluded", None)
    finally:
        conn.close()
