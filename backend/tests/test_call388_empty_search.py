"""Guard tests for #14562 Call 388: a search that shows no cards."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest

from app.main import app
from app.routes.admin_ranking_eval import _decode_search_eval_grade_row
from app.services.database import get_db, get_db_rw
from app.utils.search_eval_batch import (
    SEARCH_EVAL_SLATE_ID,
    SEARCH_EVAL_SURFACE,
    score_search_eval_grades,
)


def _made_up_items() -> list[dict]:
    return [
        {
            "item_key": "1",
            "group": "sports",
            "count": 2,
            "query": "made up empty query one",
            "cards": [],
            "served_first_card_id": None,
            "served_incomplete": False,
        },
        {
            "item_key": "2",
            "group": "sports",
            "count": 2,
            "query": "made up empty query two",
            "cards": [],
            "served_first_card_id": None,
            "served_incomplete": False,
        },
        {
            "item_key": "3",
            "group": "sports",
            "count": 2,
            "query": "made up empty query three",
            "cards": [],
            "served_first_card_id": None,
            "served_incomplete": False,
        },
        {
            "item_key": "4",
            "group": "sports",
            "count": 3,
            "query": "made up query with cards",
            "cards": [{"card_id": "future:101", "title": "Made Up Card"}],
            "served_first_card_id": "future:101",
            "served_incomplete": False,
        },
    ]


def test_call388_rule2_and_rule6_pinned_empty_and_nonempty_scores() -> None:
    items = _made_up_items()
    grades = [
        {"item_key": "1", "answer": "nothing_fits", "chosen_card_id": None},
        {"item_key": "2", "answer": "something_should_have_come_up", "chosen_card_id": None},
        {"item_key": "3", "answer": "unclear", "chosen_card_id": None},
        {"item_key": "4", "answer": "nothing_fits", "chosen_card_id": None},
    ]
    res = score_search_eval_grades(items, grades)
    hw = res["weighted_headline"]
    assert hw["nothing_shown_nothing_fit"] == 2
    assert hw["nothing_shown_something_fit"] == 2
    assert hw["unclear"] == 2
    assert hw["wrong_first"] == 3


def test_call388_rule4_pre_change_empty_search_grades_ignored_and_reasked() -> None:
    items = _made_up_items()
    cand_map = {str(c["item_key"]): c for c in items}
    old_empty = SimpleNamespace(
        id=1,
        item_key="1",
        note=json.dumps({"answer": "nothing_fits", "chosen_card_id": None}),
        graded_at=datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc),
    )
    new_empty = SimpleNamespace(
        id=2,
        item_key="2",
        note=json.dumps({"answer": "nothing_fits", "chosen_card_id": None, "empty_search_v2": True}),
        graded_at=datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc),
    )
    old_nonempty = SimpleNamespace(
        id=3,
        item_key="4",
        note=json.dumps({"answer": "nothing_fits", "chosen_card_id": None}),
        graded_at=datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc),
    )

    d1 = _decode_search_eval_grade_row(old_empty, cand_map)
    d2 = _decode_search_eval_grade_row(new_empty, cand_map)
    d4 = _decode_search_eval_grade_row(old_nonempty, cand_map)

    assert d1["pre_call388_empty"] is True
    assert d2["pre_call388_empty"] is False
    assert d4["pre_call388_empty"] is False

    res = score_search_eval_grades(items, [d1, d2, d4])
    hw = res["weighted_headline"]
    assert hw["nothing_shown_nothing_fit"] == 2
    assert hw["wrong_first"] == 3
    assert hw["total_weight"] == 5


@pytest.mark.asyncio
async def test_call388_route_roundtrip_without_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    items = _made_up_items()
    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc),
        candidates=items,
        summary={"pass_day_pt": "2026-12-15"},
    )
    stored_rows: list[SimpleNamespace] = [
        SimpleNamespace(
            id=1,
            surface=SEARCH_EVAL_SURFACE,
            slate_id=SEARCH_EVAL_SLATE_ID,
            item_key="1",
            grade="neither",
            note=json.dumps({"answer": "nothing_fits", "chosen_card_id": None}),
            graded_at=datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc),
        )
    ]

    class _FakeResult:
        def __init__(self, scalar_val=None, scalars_list=None):
            self._scalar = scalar_val
            self._scalars = scalars_list or []

        def scalar_one_or_none(self):
            return self._scalar

        def scalars(self):
            return self

        def all(self):
            return list(self._scalars)

    class _FakeDB:
        def __init__(self):
            self._calls = 0

        async def execute(self, _stmt):
            self._calls += 1
            if self._calls == 1:
                return _FakeResult(scalar_val=snap)
            return _FakeResult(scalars_list=stored_rows)

        def add(self, row):
            row.id = len(stored_rows) + 1
            row.graded_at = datetime.now(timezone.utc)
            stored_rows.append(row)

        async def commit(self):
            return None

    async def _fake_db():
        yield _FakeDB()

    from app.routes import admin_utils
    monkeypatch.setattr(admin_utils, "account_access_level", lambda req: "owner")
    app.dependency_overrides[get_db] = _fake_db
    app.dependency_overrides[get_db_rw] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Pre-Call-388 empty search grade on item 1 is re-asked (graded=0).
            r_get = await client.get(
                "/api/admin/ranking/search-eval",
                headers={"Authorization": "Bearer owner-secret-388"},
            )
            assert r_get.status_code == 200
            assert r_get.json()["graded"] == 0
            assert [it["item_key"] for it in r_get.json()["items"]] == ["1", "2", "3", "4"]

            # Submit something_should_have_come_up with optional note on empty item 1.
            r_post = await client.post(
                "/api/admin/ranking/search-eval/grade",
                headers={"Authorization": "Bearer owner-secret-388"},
                json={
                    "item_key": "1",
                    "answer": "something_should_have_come_up",
                    "note": "Expected the made up league market",
                },
            )
            assert r_post.status_code == 200
            assert stored_rows[-1].grade == "dull"

            # Reject note longer than 160 characters.
            r_too_long = await client.post(
                "/api/admin/ranking/search-eval/grade",
                headers={"Authorization": "Bearer owner-secret-388"},
                json={
                    "item_key": "1",
                    "answer": "something_should_have_come_up",
                    "note": "x" * 161,
                },
            )
            assert r_too_long.status_code == 422

            # Reject something_should_have_come_up on non-empty item 4.
            r_bad = await client.post(
                "/api/admin/ranking/search-eval/grade",
                headers={"Authorization": "Bearer owner-secret-388"},
                json={
                    "item_key": "4",
                    "answer": "something_should_have_come_up",
                },
            )
            assert r_bad.status_code == 400
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "label,made_up_note",
    [
        ("curly_apostrophes", ("a" * 120) + ("\u2019" * 40)),
        ("accented_letters", "\u00e9" * 160),
        ("emoji", "\U0001f600" * 30),
    ],
)
async def test_call388_long_unicode_notes_always_read_back_and_score(
    monkeypatch,
    label: str,
    made_up_note: str,
) -> None:
    """Pin Fable's three notes: stored <=300 chars, decode cleanly, score, and are not re-asked."""
    items = _made_up_items()
    snap = SimpleNamespace(slate_id=SEARCH_EVAL_SLATE_ID, candidates=items, summary={})
    stored_rows: list[SimpleNamespace] = []

    class _FakeResult:
        def __init__(self, scalar_val=None, scalars_list=None):
            self._scalar = scalar_val
            self._scalars = scalars_list or []

        def scalar_one_or_none(self):
            return self._scalar

        def scalars(self):
            return self

        def all(self):
            return list(self._scalars)

    class _FakeSession:
        async def execute(self, stmt, *_a, **_kw):
            sql = str(stmt)
            if "ranking_slate_snapshots" in sql:
                return _FakeResult(scalar_val=snap)
            return _FakeResult(scalars_list=stored_rows)

        def add(self, obj):
            obj.id = len(stored_rows) + 1
            obj.graded_at = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)
            stored_rows.append(obj)

        async def commit(self):
            return None

    async def _fake_db():
        yield _FakeSession()

    from app.routes import admin_utils
    monkeypatch.setattr(admin_utils, "account_access_level", lambda req: "owner")
    app.dependency_overrides[get_db] = _fake_db
    app.dependency_overrides[get_db_rw] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_post = await client.post(
                "/api/admin/ranking/search-eval/grade",
                headers={"Authorization": "Bearer owner-secret-388"},
                json={
                    "item_key": "2",
                    "answer": "something_should_have_come_up",
                    "note": made_up_note,
                },
            )
            assert r_post.status_code == 200, f"{label}: {r_post.text}"
            assert len(stored_rows) == 1
            assert len(stored_rows[0].note) <= 300

            cand_map = {str(c["item_key"]): c for c in items}
            decoded = _decode_search_eval_grade_row(stored_rows[0], cand_map)
            assert decoded["answer"] == "something_should_have_come_up", label
            assert decoded["pre_call388_empty"] is False, label

            scored = score_search_eval_grades(items, [decoded])
            assert scored["weighted_headline"]["nothing_shown_something_fit"] == 2, label

            r_get = await client.get(
                "/api/admin/ranking/search-eval",
                headers={"Authorization": "Bearer owner-secret-388"},
            )
            assert r_get.status_code == 200
            assert r_get.json()["graded"] == 1
            assert "2" not in [it["item_key"] for it in r_get.json()["items"]]
    finally:
        app.dependency_overrides.clear()
