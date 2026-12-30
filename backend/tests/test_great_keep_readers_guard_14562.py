"""Class-level guard: every stored-Keep reader on keep-fix-drop treats Great the same (#14562)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from app.utils.guess_rodeo_bank import _active_grade_block_reason
from app.utils.label_batch_mixing import (
    compute_peer_agreement,
    evaluate_single_check_answer,
    fold_great_answer,
    score_labeler_checks,
)
from app.utils.label_flagged_list import normalize_triage_flag_answer
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, SURFACE_TO_DB_MAP, summarize_batch_rows


_APP_ROOT = Path(__file__).resolve().parent.parent / "app"


def test_every_label_triage_keep_query_includes_great() -> None:
    """No RankingGrade query on label_triage may filter for keep/shareable without great."""
    offenders: list[str] = []
    keep_literal_re = re.compile(
        r'RankingGrade\.grade\s*==\s*(?:keep_grade|SURFACE_TO_DB_MAP\[SURFACE_LABEL_TRIAGE\]\["keep"\]|"shareable")'
    )
    triage_map_keep_re = re.compile(r'SURFACE_TO_DB_MAP\[SURFACE_LABEL_TRIAGE\]\["keep"\]')

    for py_file in sorted(_APP_ROOT.rglob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        lines = src.splitlines()
        for idx, line in enumerate(lines, start=1):
            window = "\n".join(lines[max(0, idx - 15) : min(len(lines), idx + 15)])
            if keep_literal_re.search(line) and "SURFACE_LABEL_TRIAGE" in window:
                if "great" not in window:
                    offenders.append(f"{py_file.relative_to(_APP_ROOT)}:{idx}: {line.strip()}")
            if triage_map_keep_re.search(line) and '["great"]' not in window:
                offenders.append(f"{py_file.relative_to(_APP_ROOT)}:{idx}: {line.strip()}")

    assert offenders == [], f"Found label_triage Keep reader(s) missing Great: {offenders}"


def test_all_keep_fix_drop_readers_treat_great_same_as_keep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every runtime reader of keep-fix-drop grades treats 'great' identically to 'keep'."""
    assert fold_great_answer("great") == "keep"
    assert fold_great_answer("GREAT") == "keep"
    assert normalize_triage_flag_answer("great") == "keep"

    # 1. guess_rodeo_bank active-grade reader
    card = SimpleNamespace(market_id=999999, version=1)
    great_row = SimpleNamespace(grade="great", note="worth sharing")
    keep_row = SimpleNamespace(grade="shareable", note="worth sharing")
    assert _active_grade_block_reason(great_row, card=card, graded_version=1) is None
    assert _active_grade_block_reason(keep_row, card=card, graded_version=1) is None

    # 2. label_batch_mixing checks + peer agreement + batch summary
    check_specs = {
        "chk:keep": {"item_key": "chk:keep", "expected_answer": "keep", "check_kind": "known_clean"},
    }
    assert score_labeler_checks({"chk:keep": "great"}, check_specs) == score_labeler_checks(
        {"chk:keep": "keep"}, check_specs
    )
    assert evaluate_single_check_answer(check_specs["chk:keep"], "great") == evaluate_single_check_answer(
        check_specs["chk:keep"], "keep"
    )
    peer = compute_peer_agreement(
        "user:1",
        [
            {"item_key": "m:1", "grader": "user:1", "grade": "great"},
            {"item_key": "m:1", "grader": "user:2", "grade": "keep"},
        ],
    )
    assert peer["peer_overlap_items"] == 1
    assert peer["peer_agreement_rate"] == 1.0

    spec = {
        "batch_id": "guard-great-1",
        "surface": SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": "Guard",
        "used_for": "Guard",
        "custom_mixer": "sequential",
        "real_items": [
            {"item_key": "m:1", "kind": "keep_fix_drop", "prompt": "P", "card": {"title": "C1", "category": "Sports"}}
        ],
        "planted_items": [],
        "known_clean_items": [],
    }
    summary = summarize_batch_rows(
        "guard-great-1",
        [{"slate_id": "guard-great-1", "surface": SURFACE_LABEL_TRIAGE, "grader": "user:1", "expert": True, "position": 1, "item_key": "m:1", "grade": "great", "note": "", "graded_at": "2025-01-15T10:00:00+00:00"}],
        grader="user:1",
        spec_override=spec,
    )
    assert summary["keep_count"] == 1
    assert summary["great_count"] == 1

    # 3. _load_owner_kept_triage_cards SQL filter includes both keep and great DB codes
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
            return _ScalarResult(["ev:great-1"] if self._call == 1 else [])

    monkeypatch.setattr(admin_ranking_eval, "_label_l1_cache_enabled", lambda: True)
    monkeypatch.setattr(admin_ranking_eval, "_l1_get_slate_by_id", lambda *_a, **_k: None)
    asyncio.run(admin_ranking_eval._load_owner_kept_triage_cards(_FakeDb()))
    sql_text, params = captured_sql[0]
    assert "row_number() OVER" in sql_text
    assert ".grade IN" in sql_text
    flattened: set[str] = set()
    for val in params.values():
        if isinstance(val, (list, tuple, set)):
            flattened.update(str(item) for item in val)
        else:
            flattened.add(str(val))
    assert {
        SURFACE_TO_DB_MAP[SURFACE_LABEL_TRIAGE]["keep"],
        SURFACE_TO_DB_MAP[SURFACE_LABEL_TRIAGE]["great"],
    }.issubset(flattened)
