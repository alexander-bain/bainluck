"""Guard tests for saving the server-served card with each RankingGrade (#14083, 833: B)."""

from __future__ import annotations

import pathlib
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.models.models import RankingGrade
from app.routes.admin_ranking_eval import _decode_grade_row
from app.utils.ranking_grade_card import build_ranking_grade, require_served_card


def test_require_served_card_rejects_missing_or_empty() -> None:
    """Guard: an answer saved without its card fails."""
    with pytest.raises(ValueError, match="served card"):
        require_served_card(None)
    with pytest.raises(ValueError, match="served card"):
        require_served_card({})
    with pytest.raises(ValueError, match="served card"):
        build_ranking_grade(
            slate_id="s1",
            surface="label_rodeo_in_play",
            grader="owner",
            expert=True,
            position=1,
            item_key="rodeo:m1",
            grade="shareable",
            served_card=None,
        )


def test_build_ranking_grade_deep_copies_served_card_with_numbers() -> None:
    """Server's own copy of the served card and its numbers are preserved independently."""
    original = {
        "item_key": "rodeo:m1",
        "kind": "chance",
        "title": "Synthetic team wins the cup",
        "probability": 63,
        "number": 63,
    }
    row = build_ranking_grade(
        slate_id="rodeo_in_play",
        surface="label_rodeo_in_play",
        grader="owner",
        expert=True,
        position=1,
        item_key="rodeo:m1",
        grade="shareable",
        served_card=original,
    )
    original["probability"] = 12
    assert isinstance(row, RankingGrade)
    assert row.served_card_json == {
        "item_key": "rodeo:m1",
        "kind": "chance",
        "title": "Synthetic team wins the cup",
        "probability": 63,
        "number": 63,
    }
    decoded = _decode_grade_row(
        SimpleNamespace(
            slate_id=row.slate_id,
            surface=row.surface,
            grader=row.grader,
            expert=row.expert,
            position=row.position,
            item_key=row.item_key,
            grade=row.grade,
            note=row.note,
            graded_at=None,
            served_card_json=row.served_card_json,
        )
    )
    assert decoded["served_card"]["probability"] == 63


def test_no_direct_ranking_grade_instantiation_in_app_code() -> None:
    """Every grade write in backend/app/ must go through build_ranking_grade."""
    app_root = pathlib.Path(__file__).resolve().parents[1] / "app"
    allowed = {
        app_root / "utils" / "ranking_grade_card.py",
        app_root / "models" / "models.py",
    }
    offenders: list[str] = []
    for py_file in sorted(app_root.rglob("*.py")):
        if py_file in allowed:
            continue
        text = py_file.read_text(encoding="utf-8")
        if "RankingGrade(" in text:
            offenders.append(str(py_file.relative_to(app_root)))
    assert offenders == []


@pytest.mark.asyncio
async def test_post_label_grade_rejects_missing_card_and_saves_served_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /label/grade fails if the resolved card is empty, and stores served_card_json when present."""
    from app.routes import admin_ranking_eval as eval_route
    from app.services import database as db_mod

    added_rows: list[Any] = []

    class _FakeResult:
        def scalars(self):
            return self

        def all(self):
            return []

    class _FakeDB:
        def add(self, obj: Any) -> None:
            added_rows.append(obj)

        async def execute(self, *_args, **_kwargs):
            return _FakeResult()

        async def commit(self) -> None:
            return None

    async def _fake_db():
        yield _FakeDB()

    monkeypatch.setattr(eval_route, "_check_admin_secret", lambda *a, **kw: None)
    monkeypatch.setattr(eval_route, "_resolve_label_grader", lambda *a, **kw: "owner")
    monkeypatch.setattr(eval_route, "account_access_level", lambda *_a, **_kw: "owner", raising=False)
    monkeypatch.setattr(
        "app.routes.admin_utils.account_access_level",
        lambda *_a, **_kw: "owner",
    )

    async def _noop_credit(*_a, **_kw):
        return {}

    async def _noop_commit(*_a, **_kw):
        return None

    monkeypatch.setattr(eval_route.cu_inbox_service, "ordinary_credit", _noop_credit)
    monkeypatch.setattr(eval_route.cu_inbox_service, "commit_answer", _noop_commit)

    served_item = {
        "item_key": "rodeo:999001",
        "position": 1,
        "kind": "chance",
        "title": "Synthetic club wins the match",
        "probability": 41,
    }
    monkeypatch.setattr(
        eval_route,
        "get_mixed_batch_items",
        lambda *_a, **_kw: [served_item],
    )

    async def _async_spec(*_a, **_kw):
        return {
            "batch_id": eval_route.BATCH_RODEO_IN_PLAY,
            "surface": "label_triage",
            "title": "Rodeo",
            "items": [served_item],
        }

    monkeypatch.setattr(eval_route, "load_rodeo_in_play_spec", _async_spec)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[db_mod.get_db_rw] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            res_ok = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"X-Grader-Name": "owner"},
                json={
                    "batch_id": eval_route.BATCH_RODEO_IN_PLAY,
                    "position": 1,
                    "item_key": "rodeo:999001",
                    "answer": "keep",
                    "grader": "owner",
                },
            )
            assert res_ok.status_code == 200, res_ok.text
            assert len(added_rows) == 1
            assert added_rows[0].served_card_json == served_item

            monkeypatch.setattr(
                eval_route,
                "build_ranking_grade",
                lambda **kw: build_ranking_grade(**{**kw, "served_card": None}),
            )
            res_fail = await client.post(
                "/api/admin/ranking/label/answers",
                headers={"X-Grader-Name": "owner"},
                json={
                    "batch_id": eval_route.BATCH_RODEO_IN_PLAY,
                    "position": 1,
                    "item_key": "rodeo:999001",
                    "answer": "keep",
                    "grader": "owner",
                },
            )
            assert res_fail.status_code == 422
    finally:
        app.dependency_overrides = prior_overrides


def test_alembic_single_head_and_revision_length() -> None:
    """Migration stays single-head and <= 32 chars."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_dir = pathlib.Path(__file__).resolve().parents[1]
    script_dir = ScriptDirectory.from_config(Config(str(backend_dir / "alembic.ini")))
    heads = script_dir.get_heads()
    assert heads == ["ranking_grades_card_833b"]
    assert len(heads[0]) <= 32


@pytest.mark.asyncio
async def test_game_nugget_grade_rejects_missing_nugget_with_no_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard: missing game nugget returns 422 and writes no RankingGrade row."""
    from app.routes import admin_ranking_eval as eval_route
    from app.routes import events as events_route
    from app.services import database as db_mod

    added_rows: list[Any] = []

    class _FakeDB:
        def add(self, obj: Any) -> None:
            added_rows.append(obj)

        async def commit(self) -> None:
            return None

    async def _fake_db():
        yield _FakeDB()

    monkeypatch.setattr(eval_route, "_check_admin_secret", lambda *a, **kw: None)

    async def _fake_nuggets(eid: int, *_a, **_kw):
        return {"event_id": eid, "nuggets": [{"id": "nug-real", "position": 1, "probability": 0.55}]}

    monkeypatch.setattr(events_route, "build_event_nuggets", _fake_nuggets)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[db_mod.get_db_rw] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            res = await client.post(
                "/api/admin/ranking/game-nuggets/grades",
                json={
                    "slate_id": "game-nuggets-2024-01-15",
                    "event_id": 15353569,
                    "nugget_id": "nug-missing",
                    "position": 1,
                    "grade": "yes",
                    "grader": "owner",
                },
            )
            assert res.status_code == 422
            assert added_rows == []

            async def _raise_503(*_a, **_kw):
                from fastapi import HTTPException

                raise HTTPException(status_code=503, detail="nugget builder timed out")

            monkeypatch.setattr(events_route, "build_event_nuggets", _raise_503)
            res_503 = await client.post(
                "/api/admin/ranking/game-nuggets/grades",
                json={
                    "slate_id": "game-nuggets-2024-01-15",
                    "event_id": 15353569,
                    "nugget_id": "nug-real",
                    "position": 1,
                    "grade": "yes",
                    "grader": "owner",
                },
            )
            assert res_503.status_code == 503
            assert added_rows == []
    finally:
        app.dependency_overrides = prior_overrides
