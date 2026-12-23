"""Guard tests for #14562 Call 387 (Decision 826: A): the fifth answer, Great."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
import pytest
from sqlalchemy import create_engine, text

from app.utils.daily_label_set import build_daily_triage_spec
from app.utils.game_cards_label_batch import build_game_cards_triage_spec
from app.utils.guess_rodeo_bank import _active_grade_block_reason
from app.utils.label_batch_mixing import (
    compute_peer_agreement,
    evaluate_single_check_answer,
    fold_great_answer,
    score_labeler_checks,
)
from app.utils.label_flagged_list import build_daily_flagged_list, normalize_triage_flag_answer
from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS
from app.utils.rodeo_in_play_label_batch import (
    RODEO_IN_PLAY_CHOICES,
    RODEO_IN_PLAY_INSTRUCTIONS,
    RODEO_IN_PLAY_INTRO,
    RODEO_IN_PLAY_USED_FOR,
    build_rodeo_in_play_spec,
)
from app.utils.unified_labeling import (
    UNIFIED_LABEL_BATCHES,
    compute_owner_agreement,
    decode_label_grade,
    encode_label_grade,
    summarize_batch_rows,
)

REPO_BACKEND = Path(__file__).resolve().parents[1]
MIGRATION_PATH = REPO_BACKEND / "alembic" / "versions" / "ranking_grades_great_826a.py"

FIVE_ANSWERS = ("great", "keep", "fix", "dull", "drop")


def _assert_names_all_five_or_none(text_val: str, *, label: str) -> None:
    lower = text_val.lower()
    present = [ans for ans in FIVE_ANSWERS if ans in lower]
    if present:
        assert len(present) == 5, f"{label} names {present} instead of all five or none: {text_val!r}"


def test_call387_rule1_and_rule2_choices_order_and_words() -> None:
    assert [c["value"] for c in KEEP_FIX_DROP_CHOICES] == list(FIVE_ANSWERS)
    assert KEEP_FIX_DROP_CHOICES[0] == {
        "value": "great",
        "label": "Great",
        "hint": "One of the best. A card you would show a friend.",
    }
    assert KEEP_FIX_DROP_INSTRUCTIONS[0] == "Great: One of the best. A card you would show a friend."

    assert [c["value"] for c in RODEO_IN_PLAY_CHOICES] == list(FIVE_ANSWERS)
    assert RODEO_IN_PLAY_CHOICES[0] == {
        "value": "great",
        "label": "Great",
        "hint": "One of the best. A card you would show a friend; leaves it in play.",
    }
    assert RODEO_IN_PLAY_INSTRUCTIONS[0] == (
        "Great: One of the best. A card you would show a friend; leaves it in play."
    )

    # Non-keep_fix_drop surfaces do not gain 'great'.
    for kind_surface in ("label_claim", "label_compare", "label_outside_100"):
        assert encode_label_grade(kind_surface, "great") is None


def test_call387_rule3_migration_contract_and_roundtrip() -> None:
    assert MIGRATION_PATH.exists()
    spec = importlib.util.spec_from_file_location("ranking_grades_great_826a", MIGRATION_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert len(mod.revision) <= 32
    assert mod.down_revision == "ranking_grades_dull_811a"

    assert encode_label_grade("label_triage", "great") == "great"
    assert decode_label_grade("label_triage", "great") == "great"

    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE ranking_grades ("
                "id INTEGER PRIMARY KEY, "
                "grade VARCHAR(20) NOT NULL, "
                "CONSTRAINT ck_ranking_grades_grade CHECK (grade IN ('shareable', 'interesting', 'neither', 'dull'))"
                ")"
            )
        )
        ctx = MigrationContext.configure(conn)
        orig_op = getattr(mod, "op", None)
        mod.op = Operations(ctx)
        try:
            mod.upgrade()
        finally:
            mod.op = orig_op
        conn.execute(text("INSERT INTO ranking_grades (id, grade) VALUES (1, 'great')"))


def test_call387_rule4_fold_great_and_in_play_rule() -> None:
    assert fold_great_answer("great") == "keep"
    assert fold_great_answer("GREAT") == "keep"
    assert fold_great_answer("keep") == "keep"
    assert fold_great_answer("fix") == "fix"

    class _Card:
        version = 1
        updated_at = None

    class _Row:
        grade = "great"
        graded_at = None

    assert _active_grade_block_reason(_Row(), card=_Card(), graded_version=1) is None

    # Flagged list, peer agreement, owner agreement fold great -> keep.
    assert normalize_triage_flag_answer("great") == "keep"
    flagged = build_daily_flagged_list(
        "2025-01-15",
        [{"item_key": "m:1", "grader": "user:1", "grade": "great", "note": ""}],
        None,
        None,
    )
    assert flagged["items"] == []

    peer = compute_peer_agreement(
        "user:1",
        [
            {"grader": "user:1", "item_key": "m:1", "grade": "great"},
            {"grader": "user:2", "item_key": "m:1", "grade": "keep"},
        ],
    )
    assert peer["peer_matched_items"] == 1
    assert peer["peer_agreement_rate"] == 1.0

    owner = compute_owner_agreement({"m:1": "great"}, {"m:1": "keep"})
    assert owner["owner_exact_matched_items"] == 1
    assert owner["owner_agreement_rate"] == 1.0


@pytest.mark.parametrize(
    ("planted", "grader_ans", "expected_right"),
    [
        ("keep", "great", True),
        ("keep", "keep", True),
        ("keep", "fix", False),
        ("fix", "great", False),
        ("drop", "great", False),
        ("drop", "drop", True),
    ],
)
def test_call387_rule5_pinned_planted_cases(planted: str, grader_ans: str, expected_right: bool) -> None:
    check_specs = {
        "chk:1": {
            "check_kind": "planted" if planted != "keep" else "known_clean",
            "expected_answer": planted,
            "accepted_catch_answers": [planted] if planted != "keep" else [],
            "false_alarm_answers": ["fix", "dull", "drop"] if planted == "keep" else [],
        }
    }
    res = score_labeler_checks({"chk:1": grader_ans}, check_specs)
    if planted == "keep":
        assert (res["false_alarms"] == 0) is expected_right
    else:
        assert (res["planted_caught"] == 1) is expected_right

    single = evaluate_single_check_answer(check_specs["chk:1"], grader_ans)
    assert single["caught"] is expected_right


def test_call387_rule5_six_made_up_cards_keep_total_3_great_count_2() -> None:
    spec = {
        "batch_id": "test-call387-6",
        "surface": "label_triage",
        "question_kind": "keep_fix_drop",
        "title": "Test 6",
        "used_for": "Test",
        "custom_mixer": "sequential",
        "real_items": [
            {"item_key": f"m:{i}", "kind": "keep_fix_drop", "prompt": "How is it?", "card": {"title": f"Card {i}", "category": "Sports"}}
            for i in range(1, 7)
        ],
        "planted_items": [],
        "known_clean_items": [],
    }
    answers = ["great", "keep", "fix", "dull", "drop", "great"]
    rows = [
        {
            "slate_id": "test-call387-6",
            "surface": "label_triage",
            "grader": "user:1",
            "expert": True,
            "position": idx,
            "item_key": f"m:{idx}",
            "grade": ans,
            "note": "",
            "graded_at": f"2025-01-15T10:0{idx}:00+00:00",
        }
        for idx, ans in enumerate(answers, start=1)
    ]
    summary = summarize_batch_rows("test-call387-6", rows, grader="user:1", spec_override=spec)
    assert summary["keep_count"] == 3
    assert summary["great_count"] == 2
    assert summary["answer_counts"] == {"great": 2, "keep": 3, "fix": 1, "dull": 1, "drop": 1}


def test_call387_rule6_wording_names_all_five_or_none() -> None:
    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        if spec.get("question_kind") == "keep_fix_drop":
            for field in ("title", "short_label", "intro"):
                _assert_names_all_five_or_none(str(spec.get(field) or ""), label=f"{batch_id}.{field}")

    daily_spec = build_daily_triage_spec(
        slate={"slate_id": "discover-2025-01-15", "candidates": [], "served_order": []},
        day_str="2025-01-15",
        today_str="2025-01-15",
    )
    for field in ("title", "short_label", "intro"):
        _assert_names_all_five_or_none(str(daily_spec.get(field) or ""), label=f"daily.{field}")

    gc_spec = build_game_cards_triage_spec(items=[])
    for field in ("title", "short_label", "intro"):
        _assert_names_all_five_or_none(str(gc_spec.get(field) or ""), label=f"game_cards.{field}")

    in_play_spec = build_rodeo_in_play_spec(items=[])
    for field in ("title", "short_label", "intro"):
        _assert_names_all_five_or_none(str(in_play_spec.get(field) or ""), label=f"rodeo_in_play.{field}")
    assert "once rodeo has enough cards without it" in RODEO_IN_PLAY_USED_FOR.lower()
    assert "once rodeo has enough cards without it" in RODEO_IN_PLAY_INTRO.lower()


def test_load_owner_kept_triage_cards_includes_owner_great(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from app.routes import admin_ranking_eval

    captured_sql: list[tuple[str, dict[str, object]]] = []

    class _ScalarResult:
        def __init__(self, rows: list[object]) -> None:
            self._rows = rows

        def scalars(self) -> "_ScalarResult":
            return self

        def all(self) -> list[object]:
            return self._rows

    class _FakeDb:
        def __init__(self) -> None:
            self._call = 0

        async def execute(self, stmt):
            self._call += 1
            compiled = stmt.compile()
            captured_sql.append((str(compiled), dict(compiled.params)))
            if self._call == 1:
                return _ScalarResult(["ev:great-1", "ev:keep-2"])
            return _ScalarResult([])

    monkeypatch.setattr(admin_ranking_eval, "_label_l1_cache_enabled", lambda: True)
    monkeypatch.setattr(admin_ranking_eval, "_l1_get_slate_by_id", lambda *_a, **_k: None)

    db = _FakeDb()
    result = asyncio.run(admin_ranking_eval._load_owner_kept_triage_cards(db))
    assert result == []
    assert len(captured_sql) >= 1
    sql_text, params = captured_sql[0]
    assert "row_number() OVER" in sql_text
    assert ".grade IN" in sql_text
    flattened: set[str] = set()
    for val in params.values():
        if isinstance(val, (list, tuple, set)):
            flattened.update(str(item) for item in val)
        else:
            flattened.add(str(val))
    assert {"shareable", "great"}.issubset(flattened)
