"""Guard tests for saving the server-served card with each RankingGrade (#14083, 833: B, Call 398)."""

from __future__ import annotations

import pathlib
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.models.models import RankingGrade
from app.routes.admin_ranking_eval import _decode_grade_row
from app.utils.ranking_grade_card import build_ranking_grade, snapshot_card_or_marker


def test_missing_served_card_stores_marker_instead_of_refusing() -> None:
    """Call 398: missing or empty served card never raises; it stores the missing-snapshot marker."""
    assert snapshot_card_or_marker(None) == {"snapshot": "missing", "reason": "card_unavailable"}
    assert snapshot_card_or_marker({}, missing_reason="empty_item") == {
        "snapshot": "missing",
        "reason": "empty_item",
    }
    row = build_ranking_grade(
        slate_id="s1",
        surface="label_rodeo_in_play",
        grader="owner",
        expert=True,
        position=1,
        item_key="rodeo:m1",
        grade="shareable",
        served_card=None,
    )
    assert isinstance(row, RankingGrade)
    assert row.served_card_json == {"snapshot": "missing", "reason": "card_unavailable"}


def test_build_ranking_grade_deep_copies_and_decode_respects_include_flag() -> None:
    """Served card is deep-copied; _decode_grade_row omits it unless include_served_card=True."""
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
    assert row.served_card_json == {
        "item_key": "rodeo:m1",
        "kind": "chance",
        "title": "Synthetic team wins the cup",
        "probability": 63,
        "number": 63,
    }
    row_ns = SimpleNamespace(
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
    assert "served_card" not in _decode_grade_row(row_ns)
    assert _decode_grade_row(row_ns, include_served_card=True)["served_card"]["probability"] == 63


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
async def test_post_label_answer_saves_served_card_and_allows_missing_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /label/answers saves served_card_json and still returns 200 with missing marker if card is None."""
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
            res_missing = await client.post(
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
            assert res_missing.status_code == 200, res_missing.text
            assert len(added_rows) == 2
            assert added_rows[1].served_card_json == {
                "snapshot": "missing",
                "reason": "card_unavailable",
            }
    finally:
        app.dependency_overrides = prior_overrides


def test_alembic_single_head_and_revision_length() -> None:
    """Migration stays single-head and <= 32 chars."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend_dir = pathlib.Path(__file__).resolve().parents[1]
    script_dir = ScriptDirectory.from_config(Config(str(backend_dir / "alembic.ini")))
    heads = script_dir.get_heads()
    assert len(heads) == 1
    assert len(heads[0]) <= 32
    history_revs = {rev.revision for rev in script_dir.walk_revisions(base="base", head=heads[0])}
    assert "ranking_grades_card_833b" in history_revs


@pytest.mark.asyncio
async def test_game_nugget_grade_saves_rebuilt_or_missing_marker_without_refusing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call 398: game-nuggets/grades never refuses on missing/failed rebuild; stores marker or rebuilt_at_answer."""
    from fastapi import HTTPException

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
            res_ok = await client.post(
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
            assert res_ok.status_code == 200, res_ok.text
            assert added_rows[0].served_card_json == {
                "id": "nug-real",
                "position": 1,
                "probability": 0.55,
                "snapshot": "rebuilt_at_answer",
            }

            res_missing = await client.post(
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
            assert res_missing.status_code == 200, res_missing.text
            assert added_rows[1].served_card_json == {
                "snapshot": "missing",
                "reason": "nugget_not_in_rebuilt_list",
            }

            async def _raise_503(*_a, **_kw):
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
            assert res_503.status_code == 200, res_503.text
            assert added_rows[2].served_card_json == {
                "snapshot": "missing",
                "reason": "game_nuggets_rebuild_http_503",
            }
    finally:
        app.dependency_overrides = prior_overrides


@pytest.mark.asyncio
async def test_cu_label_inbox_submit_invalid_task_saves_missing_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call 398: invalid inbox task never blocks saving the answer; stores inbox_task_invalid."""
    from app.services import cu_label_inbox as inbox_service

    added_rows: list[Any] = []

    class _FakeDB:
        def add(self, obj: Any) -> None:
            added_rows.append(obj)

        async def commit(self) -> None:
            return None

    book = {
        "active": {
            "items": [
                {
                    "key": "search:synthetic-1",
                    "flip": False,
                    "task": {"purpose": "pair"},  # invalid Exercise payload
                }
            ],
            "done": {},
        },
        "checks": {},
    }

    async def _fake_assigned(*_a, **_kw):
        return ("uid-1", book, 1)

    async def _fake_save(*_a, **_kw):
        return None

    monkeypatch.setattr(inbox_service, "assigned", _fake_assigned)
    monkeypatch.setattr(inbox_service, "save", _fake_save)
    monkeypatch.setattr(inbox_service, "account_access_level", lambda *_a, **_kw: "owner")
    monkeypatch.setattr(inbox_service.practice, "catalog", lambda *_a, **_kw: None)
    monkeypatch.setattr(inbox_service.inbox, "answer", lambda *_a, **_kw: ("label_inbox", "keep"))

    body = SimpleNamespace(
        batch_id="unified-2024-01-15",
        position=1,
        item_key="search:synthetic-1",
        answer="keep",
        note=None,
        elapsed_ms=100,
    )
    res = await inbox_service.submit(_FakeDB(), SimpleNamespace(), body, None)
    assert res["status"] == "ok"
    assert len(added_rows) == 1
    assert added_rows[0].served_card_json == {
        "snapshot": "missing",
        "reason": "inbox_task_invalid",
    }


@pytest.mark.asyncio
async def test_get_grades_omits_served_card_by_default_and_includes_when_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call 398: GET /api/admin/ranking/grades omits served_card by default and includes with include_served_card=true."""
    from app.routes import admin_ranking_eval as eval_route
    from app.services import database as db_mod

    fake_row = SimpleNamespace(
        id=1,
        slate_id="2024-01-15",
        surface="discover",
        grader="owner",
        expert=True,
        position=1,
        item_key="ev:1",
        grade="shareable",
        note=None,
        graded_at=datetime(2024, 1, 15, 12, 0, tzinfo=timezone.utc),
        served_card_json={"item_key": "ev:1", "title": "Synthetic event"},
    )

    class _FakeResult:
        def scalars(self):
            return self

        def all(self):
            return [fake_row]

    class _FakeDB:
        async def execute(self, *_args, **_kwargs):
            return _FakeResult()

    async def _fake_db():
        yield _FakeDB()

    monkeypatch.setattr(eval_route, "_check_admin_secret", lambda *a, **kw: None)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[db_mod.get_db] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            res_default = await client.get("/api/admin/ranking/grades?slate_id=2024-01-15")
            assert res_default.status_code == 200, res_default.text
            assert "served_card" not in res_default.json()["grades"][0]

            res_with = await client.get(
                "/api/admin/ranking/grades?slate_id=2024-01-15&include_served_card=true"
            )
            assert res_with.status_code == 200, res_with.text
            assert res_with.json()["grades"][0]["served_card"] == {
                "item_key": "ev:1",
                "title": "Synthetic event",
            }
    finally:
        app.dependency_overrides = prior_overrides


@pytest.mark.asyncio
async def test_post_pair_pick_morning_branch_guards_pair_sides_failure_call398(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call 398: morning-pair branch never refuses 422/409 from _pair_sides; stores marker."""
    from fastapi import HTTPException
    from app.routes import admin_ranking_eval as eval_route
    from app.services import database as db_mod

    monkeypatch.setattr(eval_route, "ranking_snapshots_enabled", lambda: True)

    added: list[Any] = []

    class _FakeScalarResult:
        def scalars(self):
            return self

        def all(self):
            return []

    class _FakeDB:
        async def execute(self, *_args, **_kwargs):
            return _FakeScalarResult()

        def add(self, obj: Any) -> None:
            added.append(obj)

        async def commit(self) -> None:
            return None

    async def _fake_db():
        yield _FakeDB()

    async def _fake_slate_row(*_args, **_kwargs):
        return SimpleNamespace(
            id="snap-1",
            surface="discover",
            slate_id="2024-01-15",
            captured_at=datetime(2024, 1, 15, 12, 0, tzinfo=timezone.utc),
            ranker_version="v1",
            served_order=["k1", "k2"],
            candidates=[{"item_key": "k1"}, {"item_key": "k2"}],
            summary={},
        )

    def _bad_pair_sides(*_args, **_kwargs):
        raise HTTPException(status_code=422, detail="corrupt pair sides")

    monkeypatch.setattr(eval_route, "_check_admin_secret", lambda *a, **kw: None)
    monkeypatch.setattr(eval_route, "_frozen_pair_rankers", lambda: ("r1",))
    monkeypatch.setattr(eval_route, "_slate_row", _fake_slate_row)
    monkeypatch.setattr(eval_route, "_resolve_pair_keys", lambda *_a: ["k1", "k2"])
    monkeypatch.setattr(eval_route, "_pair_sides", _bad_pair_sides)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[db_mod.get_db_rw] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            res = await client.post(
                "/api/admin/ranking/pair-picks",
                json={
                    "slate_id": "2024-01-15",
                    "pair": "r1",
                    "choice": "left",
                    "grader": "owner",
                    "opened_discover_today": False,
                },
            )
        assert res.status_code == 200, res.text
        assert len(added) == 1
        assert added[0].served_card_json == {
            "snapshot": "missing",
            "reason": "pair_sides_unavailable",
        }
    finally:
        app.dependency_overrides = prior_overrides


@pytest.mark.asyncio
async def test_post_pair_pick_explicit_branch_marks_missing_slate_call398(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call 398: explicit-pair branch with failed slate read stores missing marker with reason."""
    from fastapi import HTTPException
    from app.routes import admin_ranking_eval as eval_route
    from app.services import database as db_mod

    monkeypatch.setattr(eval_route, "ranking_snapshots_enabled", lambda: True)

    added: list[Any] = []

    class _FakeScalarResult:
        def scalars(self):
            return self

        def all(self):
            return []

    class _FakeDB:
        async def execute(self, *_args, **_kwargs):
            return _FakeScalarResult()

        def add(self, obj: Any) -> None:
            added.append(obj)

        async def commit(self) -> None:
            return None

    async def _fake_db():
        yield _FakeDB()

    async def _missing_slate(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="no slate")

    monkeypatch.setattr(eval_route, "_check_admin_secret", lambda *a, **kw: None)
    monkeypatch.setattr(eval_route, "load_pairs", lambda: {"2024-01-15": {"explicit-r1": ("k1", "k2")}})
    monkeypatch.setattr(eval_route, "_slate_row", _missing_slate)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[db_mod.get_db_rw] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            res = await client.post(
                "/api/admin/ranking/pair-picks",
                json={
                    "slate_id": "2024-01-15",
                    "pair": "explicit-r1",
                    "choice": "right",
                    "grader": "owner",
                    "opened_discover_today": True,
                    "candidate_keys": ["k1", "k2"],
                },
            )
        assert res.status_code == 200, res.text
        assert len(added) == 1
        assert added[0].served_card_json == {
            "snapshot": "missing",
            "reason": "pair_slate_unavailable",
        }
    finally:
        app.dependency_overrides = prior_overrides


@pytest.mark.asyncio
async def test_grade_save_with_non_json_datetime_in_snapshot_stores_marker_call398(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Call 398: non-JSON value (datetime) in served card stores marker and saves 200."""
    from app.routes import admin_ranking_eval as eval_route
    from app.services import database as db_mod

    added: list[Any] = []

    class _FakeDB:
        def add(self, obj: Any) -> None:
            added.append(obj)

        async def commit(self) -> None:
            return None

    async def _fake_db():
        yield _FakeDB()

    async def _fake_slate_row(*_args, **_kwargs):
        return SimpleNamespace(
            id="snap-1",
            surface="discover",
            slate_id="2024-01-15",
            captured_at=datetime(2024, 1, 15, 12, 0, tzinfo=timezone.utc),
            ranker_version="v1",
            served_order=["ev:1"],
            candidates=[
                {
                    "item_key": "ev:1",
                    "title": "Synthetic event",
                    "card_type": "future",
                    "card": {
                        "item_key": "ev:1",
                        "type": "future",
                        "title": "Synthetic event",
                        "card_type": "future",
                        "captured_dt": datetime(2024, 1, 15, 12, 0, tzinfo=timezone.utc),
                    },
                    "captured_dt": datetime(2024, 1, 15, 12, 0, tzinfo=timezone.utc),
                }
            ],
            summary={},
        )

    monkeypatch.setattr(eval_route, "_check_admin_secret", lambda *a, **kw: None)
    monkeypatch.setattr(eval_route, "ranking_snapshots_enabled", lambda: True)
    monkeypatch.setattr(eval_route, "_slate_row", _fake_slate_row)

    prior_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[db_mod.get_db_rw] = _fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            res = await client.post(
                "/api/admin/ranking/grades",
                json={
                    "slate_id": "2024-01-15",
                    "surface": "discover",
                    "grader": "owner",
                    "expert": True,
                    "position": 1,
                    "item_key": "ev:1",
                    "grade": "shareable",
                },
            )
        assert res.status_code == 200, res.text
        assert len(added) == 1
        assert added[0].served_card_json == {
            "snapshot": "missing",
            "reason": "non_json_snapshot",
        }
    finally:
        app.dependency_overrides = prior_overrides
