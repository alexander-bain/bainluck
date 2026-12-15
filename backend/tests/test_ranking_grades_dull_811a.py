"""Guard tests for #14562 Decision 811: A ('dull' in ck_ranking_grades_grade and all readers)."""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import CheckConstraint, create_engine, text

from app.models.models import RankingGrade
from app.routes.admin_ranking_eval import GRADES, _decode_grade_row
from app.utils.label_flagged_list import _ANSWER_ALIASES, build_daily_flagged_list, normalize_triage_flag_answer
from app.utils.ranking_eval import grading_sheet
from app.utils.sibling_family_exam import GROUPING_GRADE_TO_EXAM_BUCKET, normalize_exam_human_grade
from app.utils.unified_labeling import (
    DB_TO_DISCOVER_SINGLE_ANSWER,
    DB_TO_TRIAGE_ANSWER,
    _ANSWER_REVIEW_PRIORITY,
    _DISCOVER_SINGLE_TO_DB,
    _TRIAGE_TO_DB,
    compute_owner_agreement,
    decode_label_grade,
    encode_label_grade,
)

REPO_BACKEND = Path(__file__).resolve().parents[1]
MIGRATION_PATH = REPO_BACKEND / "alembic" / "versions" / "ranking_grades_dull_811a.py"
RODEO_H2H_SCRIPT = REPO_BACKEND / "scripts" / "rodeo_head_to_head_800.py"


def _ck_ranking_grades_values() -> set[str]:
    for constraint in RankingGrade.__table__.constraints:
        if isinstance(constraint, CheckConstraint) and constraint.name == "ck_ranking_grades_grade":
            sql = str(constraint.sqltext)
            vals = set(re.findall(r"'([a-z_]+)'", sql))
            if vals:
                return vals
    raise AssertionError("ck_ranking_grades_grade constraint not found on RankingGrade")


def _rodeo_h2h_grade_norm_keys() -> set[str]:
    tree = ast.parse(RODEO_H2H_SCRIPT.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "grade_norm" and isinstance(node.value, ast.Dict):
                    return {
                        k.value
                        for k in node.value.keys
                        if isinstance(k, ast.Constant) and isinstance(k.value, str)
                    }
    raise AssertionError("grade_norm dict not found in scripts/rodeo_head_to_head_800.py")


def _assert_every_reader_knows(grade_values: set[str]) -> None:
    missing: dict[str, set[str]] = {}
    readers: dict[str, set[str]] = {
        "admin_ranking_eval.GRADES": set(GRADES),
        "ranking_eval.grading_sheet.grades_allowed": set(
            grading_sheet({"candidates": [], "served_order": []})["grades_allowed"]
        ),
        "unified_labeling._TRIAGE_TO_DB": set(_TRIAGE_TO_DB.values()),
        "unified_labeling.DB_TO_TRIAGE_ANSWER": set(DB_TO_TRIAGE_ANSWER),
        "unified_labeling._DISCOVER_SINGLE_TO_DB": set(_DISCOVER_SINGLE_TO_DB.values()),
        "unified_labeling.DB_TO_DISCOVER_SINGLE_ANSWER": set(DB_TO_DISCOVER_SINGLE_ANSWER),
        "unified_labeling._ANSWER_REVIEW_PRIORITY": set(_ANSWER_REVIEW_PRIORITY),
        "label_flagged_list._ANSWER_ALIASES": set(_ANSWER_ALIASES),
        "sibling_family_exam.GROUPING_GRADE_TO_EXAM_BUCKET": set(GROUPING_GRADE_TO_EXAM_BUCKET),
        "scripts.rodeo_head_to_head_800.grade_norm": _rodeo_h2h_grade_norm_keys(),
    }
    for name, known in readers.items():
        diff = grade_values - known
        if diff:
            missing[name] = diff
    for val in grade_values:
        if decode_label_grade("label_triage", val) not in {"keep", "fix", "drop", "dull"}:
            missing.setdefault("unified_labeling.decode_label_grade(label_triage)", set()).add(val)
        if decode_label_grade("label_outside_100", val) not in {"shareable", "interesting", "neither", "dull"}:
            missing.setdefault("unified_labeling.decode_label_grade(label_outside_100)", set()).add(val)
    assert not missing, f"Readers missing ck_ranking_grades_grade values: {missing}"


def test_ck_ranking_grades_accepts_dull_and_every_reader_knows_all_values():
    ck_values = _ck_ranking_grades_values()
    assert ck_values == {"shareable", "interesting", "neither", "dull"}

    # Every reader knows every allowed DB value.
    _assert_every_reader_knows(ck_values)

    # Fails on a value a reader doesn't know.
    with pytest.raises(AssertionError, match="unknown_grade_xyz"):
        _assert_every_reader_knows(ck_values | {"unknown_grade_xyz"})


def test_dull_round_trips_through_readers():
    assert encode_label_grade("label_triage", "dull") == "dull"
    assert decode_label_grade("label_triage", "dull") == "dull"
    assert encode_label_grade("label_outside_100", "dull") == "dull"
    assert decode_label_grade("label_outside_100", "dull") == "dull"

    class _Row:
        id = 1
        slate_id = "label-triage-v1"
        surface = "label_triage"
        grader = "tester"
        expert = True
        position = 1
        item_key = "m:1"
        grade = "dull"
        note = ""
        graded_at = None

    assert _decode_grade_row(_Row())["grade"] == "dull"
    assert normalize_triage_flag_answer("dull") == "drop"
    assert normalize_exam_human_grade("dull") == "worse"

    flagged = build_daily_flagged_list(
        day_str="2026-01-01",
        decoded_grades=[
            {
                "grader": "user:99",
                "expert": False,
                "item_key": "m:1",
                "grade": "dull",
                "note": "Too dry",
                "graded_at": "2026-01-01T12:00:00+00:00",
            }
        ],
        flagged_slate={"surface": "discover", "slate_id": "s1", "candidates": [{"item_key": "m:1", "title": "Test"}]},
        latest_slate={"surface": "discover", "slate_id": "s2", "served_order": ["m:1"], "candidates": [{"item_key": "m:1", "title": "Test"}]},
    )
    assert len(flagged["items"]) == 1
    assert flagged["items"][0]["drop_count"] == 1
    assert flagged["items"][0]["flag_count"] == 1
    assert flagged["items"][0]["majority_answer"] == "Drop"

    agreement = compute_owner_agreement({"m:1": "dull", "m:2": "dull"}, {"m:1": "dull", "m:2": "shareable"})
    assert agreement["owner_overlap_items"] == 2
    assert agreement["owner_exact_matched_items"] == 1
    assert agreement["owner_binary_matched_items"] == 1


def test_migration_811a_widens_ck_ranking_grades_grade_in_sqlite():
    spec = importlib.util.spec_from_file_location("ranking_grades_dull_811a", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert len(mod.revision) <= 32
    assert mod.revision == "ranking_grades_dull_811a"

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE ranking_grades ("
                "id INTEGER PRIMARY KEY, "
                "slate_id VARCHAR(64) NOT NULL, "
                "surface VARCHAR(32) NOT NULL, "
                "grader VARCHAR(40) NOT NULL, "
                "expert BOOLEAN NOT NULL, "
                "position INTEGER NOT NULL, "
                "item_key VARCHAR(120) NOT NULL, "
                "grade VARCHAR(16) NOT NULL, "
                "note VARCHAR(300), "
                "graded_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, "
                "CONSTRAINT ck_ranking_grades_grade CHECK (grade IN ('shareable', 'interesting', 'neither'))"
                ")"
            )
        )
        # Before upgrade: 'dull' is rejected by ck_ranking_grades_grade.
        with pytest.raises(Exception):
            conn.execute(
                text(
                    "INSERT INTO ranking_grades (id, slate_id, surface, grader, expert, position, item_key, grade) "
                    "VALUES (1, 's1', 'label_triage', 'g1', 1, 1, 'k1', 'dull')"
                )
            )

        ctx = MigrationContext.configure(conn)
        orig_op = mod.op
        mod.op = Operations(ctx)
        try:
            mod.upgrade()
            conn.execute(
                text(
                    "INSERT INTO ranking_grades (id, slate_id, surface, grader, expert, position, item_key, grade) "
                    "VALUES (1, 's1', 'label_triage', 'g1', 1, 1, 'k1', 'dull')"
                )
            )
            inserted = conn.execute(text("SELECT grade FROM ranking_grades WHERE id = 1")).scalar_one()
            assert inserted == "dull"

            conn.execute(text("DELETE FROM ranking_grades WHERE id = 1"))
            mod.downgrade()
            with pytest.raises(Exception):
                conn.execute(
                    text(
                        "INSERT INTO ranking_grades (id, slate_id, surface, grader, expert, position, item_key, grade) "
                        "VALUES (2, 's1', 'label_triage', 'g1', 1, 1, 'k2', 'dull')"
                    )
                )
        finally:
            mod.op = orig_op
    engine.dispose()
