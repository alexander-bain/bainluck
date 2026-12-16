"""Guard tests for #14562 Decision 811: A ('dull' in ck_ranking_grades_grade and all readers)."""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from httpx import ASGITransport, AsyncClient
from sqlalchemy import CheckConstraint, create_engine, text

from app.main import app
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
DISCOVER_THREE = {"shareable", "interesting", "neither"}


def _ck_ranking_grades_values() -> set[str]:
    for constraint in RankingGrade.__table__.constraints:
        if isinstance(constraint, CheckConstraint) and constraint.name == "ck_ranking_grades_grade":
            sql = str(constraint.sqltext)
            vals = set(re.findall(r"'([a-z_]+)'", sql))
            if vals:
                return vals
    raise AssertionError("ck_ranking_grades_grade constraint not found on RankingGrade")


def _rodeo_h2h_grade_norm() -> dict[str, str]:
    tree = ast.parse(RODEO_H2H_SCRIPT.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "grade_norm" and isinstance(node.value, ast.Dict):
                    return {
                        k.value: v.value
                        for k, v in zip(node.value.keys, node.value.values)
                        if isinstance(k, ast.Constant)
                        and isinstance(k.value, str)
                        and isinstance(v, ast.Constant)
                        and isinstance(v.value, str)
                    }
    raise AssertionError("grade_norm dict not found in scripts/rodeo_head_to_head_800.py")


def _assert_every_reader_knows(grade_values: set[str]) -> None:
    missing: dict[str, set[str]] = {}
    triage_readers: dict[str, set[str]] = {
        "unified_labeling._TRIAGE_TO_DB": set(_TRIAGE_TO_DB.values()),
        "unified_labeling.DB_TO_TRIAGE_ANSWER": set(DB_TO_TRIAGE_ANSWER),
        "unified_labeling._ANSWER_REVIEW_PRIORITY": set(_ANSWER_REVIEW_PRIORITY),
        "label_flagged_list._ANSWER_ALIASES": set(_ANSWER_ALIASES),
        "sibling_family_exam.GROUPING_GRADE_TO_EXAM_BUCKET": set(GROUPING_GRADE_TO_EXAM_BUCKET),
        "scripts.rodeo_head_to_head_800.grade_norm": set(_rodeo_h2h_grade_norm().keys()),
    }
    for name, known in triage_readers.items():
        diff = grade_values - known
        if diff:
            missing[name] = diff

    # Keep/fix/drop readers must return 'dull' as 'dull'.
    if "dull" in grade_values:
        if decode_label_grade("label_triage", "dull") != "dull":
            missing.setdefault("unified_labeling.decode_label_grade(label_triage)", set()).add("dull")
        if normalize_triage_flag_answer("dull") != "dull":
            missing.setdefault("label_flagged_list.normalize_triage_flag_answer", set()).add("dull")
        if _rodeo_h2h_grade_norm().get("dull") != "dull":
            missing.setdefault("scripts.rodeo_head_to_head_800.grade_norm['dull']=='dull'", set()).add("dull")

    # Discover three-value readers must stay at three values and refuse 'dull'.
    assert set(GRADES) == DISCOVER_THREE
    assert set(grading_sheet({"candidates": [], "served_order": []})["grades_allowed"]) == DISCOVER_THREE
    assert set(_DISCOVER_SINGLE_TO_DB.values()) == DISCOVER_THREE
    assert set(DB_TO_DISCOVER_SINGLE_ANSWER) == DISCOVER_THREE

    assert not missing, f"Readers missing ck_ranking_grades_grade values: {missing}"


def test_ck_ranking_grades_accepts_dull_and_readers_match_contract():
    ck_values = _ck_ranking_grades_values()
    assert ck_values == {"shareable", "interesting", "neither", "dull", "great"}

    # Every keep/fix/drop reader knows all ck values and keeps 'dull' as 'dull'; Discover stays 3-value.
    _assert_every_reader_knows(ck_values)

    # Fails on a value a reader doesn't know.
    with pytest.raises(AssertionError, match="unknown_grade_xyz"):
        _assert_every_reader_knows(ck_values | {"unknown_grade_xyz"})


@pytest.mark.asyncio
async def test_discover_grade_route_and_encode_refuse_dull(monkeypatch):
    from app.services.database import get_db_rw

    assert encode_label_grade("label_outside_100", "dull") is None

    async def _dummy_db():
        yield None

    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-secret-811a")
    monkeypatch.setenv("RANKING_SNAPSHOTS", "true")
    app.dependency_overrides[get_db_rw] = _dummy_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.post(
                "/api/admin/ranking/grades",
                headers={"Authorization": "Bearer test-admin-secret-811a"},
                json={
                    "slate_id": "slate-test",
                    "surface": "discover",
                    "grader": "tester",
                    "expert": True,
                    "position": 1,
                    "item_key": "m:1",
                    "grade": "dull",
                },
            )
        assert res.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_dull_stays_dull_across_triage_flagged_list_and_rodeo_h2h(tmp_path):
    assert encode_label_grade("label_triage", "dull") == "dull"
    assert decode_label_grade("label_triage", "dull") == "dull"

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
    assert normalize_triage_flag_answer("dull") == "dull"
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
    assert flagged["items"][0]["dull_count"] == 1
    assert flagged["items"][0]["drop_count"] == 0
    assert flagged["items"][0]["flag_count"] == 1
    assert flagged["items"][0]["majority_answer"] == "Dull"
    assert "Dull: 1" in flagged["issue_markdown"]

    # Rodeo head-to-head cmd_score counts 'dull' separately for owner and helpers.
    scripts_dir = REPO_BACKEND / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import rodeo_head_to_head_800 as h2h  # noqa: E402

    grades_path = tmp_path / "grades.json"
    key_map_path = tmp_path / "key_map.json"
    grades_path.write_text(
        json.dumps(
            [
                {"slate_id": "label-rodeo-pair-v1", "item_key": "k1", "grader": "user:1", "grade": "dull"},
                {"slate_id": "label-rodeo-pair-v1", "item_key": "k2", "grader": "user:2", "grade": "dull"},
            ]
        ),
        encoding="utf-8",
    )
    key_map_path.write_text(
        json.dumps({"items": {"k1": {"writer": "current"}, "k2": {"writer": "challenger"}}}),
        encoding="utf-8",
    )

    class _Args:
        grades = str(grades_path)
        key_map = str(key_map_path)
        owner_grader = "user:1"
        batch_id = "label-rodeo-pair-v1"

    score_res = h2h.cmd_score(_Args())
    assert score_res["owner"]["current"]["dull"] == 1
    assert score_res["owner"]["current"]["drop"] == 0
    assert score_res["helpers"]["challenger"]["dull"] == 1
    assert score_res["helpers"]["challenger"]["drop"] == 0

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


def test_every_keep_fix_drop_batch_serves_call373_four_choices() -> None:
    """Call 373 + Call 387: every keep_fix_drop batch sends Great, Keep, Fix, Dull, Drop in order."""
    from app.utils.daily_label_set import build_daily_triage_spec
    from app.utils.game_cards_label_batch import build_game_cards_triage_spec
    from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, decode_outside_grade, encode_outside_grade
    from app.utils.unified_labeling import UNIFIED_LABEL_BATCHES, build_batch_payload

    expected_choices = [
        {"value": "great", "label": "Great", "hint": "One of the best. A card you would show a friend."},
        {"value": "keep", "label": "Keep", "hint": "Good as it is."},
        {"value": "fix", "label": "Fix", "hint": "Good subject, wrong words. Say what to change in the note."},
        {"value": "dull", "label": "Dull", "hint": "Nothing wrong with it, but not interesting."},
        {"value": "drop", "label": "Drop", "hint": "Wrong or broken. Not worth fixing."},
    ]
    assert [dict(c) for c in KEEP_FIX_DROP_CHOICES] == expected_choices

    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        if spec.get("question_kind") == "keep_fix_drop":
            assert spec["choices"] == expected_choices, f"{batch_id} spec missing Call 373 choices"
            assert "dull" in str(spec.get("intro") or "").lower(), (
                f"{batch_id} intro must name Dull alongside the other three choices"
            )
            payload = build_batch_payload(batch_id)
            assert payload["choices"] == expected_choices, f"{batch_id} payload missing Call 373 choices"

    daily_spec = build_daily_triage_spec(
        slate={"slate_id": "discover-2025-02-01", "candidates": [], "served_order": []},
        day_str="2025-02-01",
        today_str="2025-02-01",
    )
    assert daily_spec["question_kind"] == "keep_fix_drop"
    assert daily_spec["choices"] == expected_choices
    assert "dull" in str(daily_spec.get("intro") or "").lower()

    game_cards_spec = build_game_cards_triage_spec(items=[])
    assert game_cards_spec["question_kind"] == "keep_fix_drop"
    assert game_cards_spec["choices"] == expected_choices

    assert encode_outside_grade("keep_fix_drop", "dull") == "dull"
    assert decode_outside_grade("keep_fix_drop", "dull") == "dull"


def test_call373_item5_rodeo_prompts_126_cards_and_no_long_dashes() -> None:
    """Fable 11:32 AM item 5 + 11:49 AM: 94+ Rodeo/Game-card prompts name Dull, 126 cards, zero em-dashes."""
    from app.utils.game_cards_label_batch import _game_card_triage_item
    from app.utils.unified_labeling import BATCH_OUTSIDE_TEST_100, UNIFIED_LABEL_BATCHES

    outside_spec = UNIFIED_LABEL_BATCHES[BATCH_OUTSIDE_TEST_100]
    assert outside_spec["title"] == "126 cards"
    assert outside_spec["short_label"] == "126 cards"
    assert "One hundred twenty-six cards" in outside_spec["intro"]

    for bid in ("label-rodeo-pair-v1", "label-rodeo-pair-v2"):
        items = UNIFIED_LABEL_BATCHES[bid]["real_items"]
        assert len(items) > 0
        for it in items:
            prompt_low = str(it.get("prompt") or "").lower()
            assert "dull" in prompt_low and "game card" in prompt_low, (
                f"{bid}:{it.get('item_key')} missing dull/game card in {it.get('prompt')!r}"
            )
            assert "keep, fix, or drop" not in prompt_low

    sample_gc = _game_card_triage_item(
        item_key="rodeo:srv-999999",
        category="Rodeo · Sports",
        date_line="srv-999999 · machine",
        prompt_text="Metro United wins the spring tournament",
        sub_text="Fictional bracket card.",
        preview_rows=[{"label": "The answer", "percent": 44, "display_value": None}],
        footer_note="Card srv-999999 (machine)",
        source="guess_rodeo:machine",
        issue_context="rodeo_id=srv-999999",
        market_ids=[999999],
    )
    assert "dull" in sample_gc["prompt"].lower() and "game card" in sample_gc["prompt"].lower()

    def _walk_no_em_dash(val: object, path: str) -> None:
        if isinstance(val, str):
            assert "\u2014" not in val, f"Unexpected em-dash at {path}: {val!r}"
        elif isinstance(val, dict):
            for k, v in val.items():
                _walk_no_em_dash(v, f"{path}.{k}")
        elif isinstance(val, (list, tuple)):
            for idx, v in enumerate(val):
                _walk_no_em_dash(v, f"{path}[{idx}]")

    _walk_no_em_dash(UNIFIED_LABEL_BATCHES, "UNIFIED_LABEL_BATCHES")
