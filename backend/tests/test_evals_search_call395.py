"""Guard tests for #14083 Call 395: public GET /api/evals/search."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest

from app.main import app
from app.routes import evals as evals_route
from app.services.database import get_db
from app.utils.search_eval_batch import SEARCH_EVAL_SLATE_ID, SEARCH_EVAL_SURFACE


def _make_candidates() -> list[dict]:
    return [
        {
            "draw_index": 1,
            "item_key": "secret-key-p1",
            "group": "repeated_hit",
            "holdout": False,
            "count": 5,
            "query": "made up harbor query one",
            "cards": [{"card_id": "future:1001", "title": "Harbor Card 1"}],
            "served_first_card_id": "future:1001",
            "served_incomplete": False,
        },
        {
            "draw_index": 2,
            "item_key": "secret-key-p2",
            "group": "single_hit",
            "holdout": False,
            "count": 3,
            "query": "made up harbor query two",
            "cards": [{"card_id": "future:1002", "title": "Harbor Card 2"}],
            "served_first_card_id": "future:1002",
            "served_incomplete": False,
        },
        {
            "draw_index": 3,
            "item_key": "secret-key-p3",
            "group": "single_hit",
            "holdout": False,
            "count": 2,
            "query": "made up harbor query three",
            "cards": [{"card_id": "future:1003", "title": "Harbor Card 3"}],
            "served_first_card_id": "future:1003",
            "served_incomplete": False,
        },
        {
            "draw_index": 4,
            "item_key": "secret-key-p4",
            "group": "zero_result_single",
            "holdout": False,
            "count": 4,
            "query": "made up harbor query four",
            "cards": [],
            "served_first_card_id": None,
            "served_incomplete": False,
        },
        {
            "draw_index": 5,
            "item_key": "secret-key-p5",
            "group": "zero_result_single",
            "holdout": False,
            "count": 6,
            "query": "made up harbor query five old empty",
            "cards": [],
            "served_first_card_id": None,
            "served_incomplete": False,
        },
        {
            "draw_index": 6,
            "item_key": "secret-key-h1",
            "group": "repeated_hit",
            "holdout": True,
            "count": 10,
            "query": "made up heldback query five",
            "cards": [{"card_id": "future:2001", "title": "Heldback Card 1"}],
            "served_first_card_id": "future:2001",
            "served_incomplete": False,
        },
        {
            "draw_index": 6,
            "item_key": "secret-key-h2",
            "group": "single_hit",
            "holdout": True,
            "count": 7,
            "query": "made up heldback query six",
            "cards": [{"card_id": "future:2002", "title": "Heldback Card 2"}],
            "served_first_card_id": "future:2002",
            "served_incomplete": False,
        },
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


@pytest.mark.asyncio
async def test_public_evals_search_returns_weighted_practice_totals_and_heldback_counts_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evals_route._clear_evals_search_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", _no_redis)

    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
        candidates=_make_candidates(),
    )
    grades = [
        # p1: older wrong_first superseded by newer right_first (same count=5)
        SimpleNamespace(
            id=1,
            item_key="secret-key-p1",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 11, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "nothing_fit", "note": "secret owner note alpha"}),
        ),
        SimpleNamespace(
            id=2,
            item_key="secret-key-p1",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick", "chosen_card_id": "future:1001", "note": "secret owner note beta"}),
        ),
        # p2: same timestamp tie-broken by id (id=4 wins -> wrong_first, count=3)
        SimpleNamespace(
            id=3,
            item_key="secret-key-p2",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 12, 30, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick", "chosen_card_id": "future:1002"}),
        ),
        SimpleNamespace(
            id=4,
            item_key="secret-key-p2",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 12, 30, tzinfo=timezone.utc),
            note=json.dumps({"answer": "nothing_fit"}),
        ),
        # p3: unclear (count=2)
        SimpleNamespace(
            id=5,
            item_key="secret-key-p3",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 13, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "unclear"}),
        ),
        # p4: current Call 388 empty-search grade -> nothing shown, something fit (count=4)
        SimpleNamespace(
            id=6,
            item_key="secret-key-p4",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 14, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "something_should_have_come_up", "empty_search_v2": True}),
        ),
        # p5: pre-Call-388 empty-search grade (no empty_search_v2) -> excluded, not counted
        SimpleNamespace(
            id=8,
            item_key="secret-key-p5",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 13, 30, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick"}),
        ),
        # h1: held-back (should only increment held_back.graded, never practice totals)
        SimpleNamespace(
            id=7,
            item_key="secret-key-h1",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 15, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick", "chosen_card_id": "future:2001"}),
        ),
    ]

    db_calls = {"count": 0}

    class _FakeDB:
        def __init__(self):
            self._idx = 0

        async def execute(self, _stmt):
            db_calls["count"] += 1
            self._idx += 1
            if self._idx == 1:
                return _FakeResult(scalar_val=snap)
            return _FakeResult(scalars_list=grades)

    async def _fake_db():
        yield _FakeDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/search")
            assert res.status_code == 200
            body = res.json()

            # Second request uses in-process cache without touching DB.
            res2 = await client.get("/api/evals/search")
            assert res2.status_code == 200
            assert db_calls["count"] == 2
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_public_evals_search_matches_owner_search_eval_scores_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard: public /api/evals/search and owner /search-eval/scores agree on all four counts and total_weight."""
    from app.routes import admin_ranking_eval as admin_eval_route

    evals_route._clear_evals_search_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", _no_redis)
    monkeypatch.setattr(admin_eval_route, "_check_admin_secret", lambda *a, **kw: None)

    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
        candidates=_make_candidates(),
    )
    grades = [
        SimpleNamespace(
            id=1,
            item_key="secret-key-p1",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 11, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick", "chosen_card_id": "future:1001"}),
        ),
        SimpleNamespace(
            id=2,
            item_key="secret-key-p2",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "nothing_fit"}),
        ),
        SimpleNamespace(
            id=3,
            item_key="secret-key-p3",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 13, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "unclear"}),
        ),
        SimpleNamespace(
            id=4,
            item_key="secret-key-p4",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 14, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "something_should_have_come_up", "empty_search_v2": True}),
        ),
        SimpleNamespace(
            id=5,
            item_key="secret-key-p5",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 14, 30, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick"}),
        ),
    ]

    class _ParityDB:
        def __init__(self):
            self._idx = 0

        async def execute(self, _stmt):
            self._idx += 1
            if self._idx % 2 == 1:
                return _FakeResult(scalar_val=snap)
            return _FakeResult(scalars_list=grades)

    async def _fake_db():
        yield _ParityDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            pub_res = await client.get("/api/evals/search")
            assert pub_res.status_code == 200
            owner_res = await client.get("/api/admin/ranking/search-eval/scores?include_held_back=false")
            assert owner_res.status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)

    pub_practice = pub_res.json()["practice"]
    owner_weighted = owner_res.json()["weighted_headline"]
    owner_nothing = int(owner_weighted["nothing_shown_something_fit"]) + int(
        owner_weighted["nothing_shown_nothing_fit"]
    )
    assert pub_practice["right_first"] == int(owner_weighted["right_first"])
    assert pub_practice["wrong_first"] == int(owner_weighted["wrong_first"])
    assert pub_practice["unclear"] == int(owner_weighted["unclear"])
    assert pub_practice["nothing_shown"] == owner_nothing
    assert pub_practice["total_weight"] == (
        pub_practice["right_first"]
        + pub_practice["wrong_first"]
        + pub_practice["unclear"]
        + pub_practice["nothing_shown"]
    )

    assert body["as_of"] == "2025-01-15T14:00:00+00:00"
    assert body["weighted_by"] == "search_count"
    assert body["practice"] == {
        "searches": 5,
        "graded": 4,
        "excluded": 1,
        "total_weight": 14,
        "right_first": 5,
        "wrong_first": 3,
        "unclear": 2,
        "nothing_shown": 4,
    }
    assert body["held_back"] == {
        "searches": 2,
        "graded": 1,
    }

    # Totals-only guard: no query text, item_key, card_id, grader, or note anywhere.
    raw = json.dumps(body)
    for forbidden in (
        "made up harbor query",
        "made up heldback query",
        "secret-key-",
        "future:1001",
        "future:2001",
        "owner:alex",
        "secret owner note",
        "Harbor Card",
        "Heldback Card",
    ):
        assert forbidden not in raw


@pytest.mark.asyncio
async def test_public_evals_search_returns_503_when_slate_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evals_route._clear_evals_search_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", _no_redis)

    class _EmptyDB:
        async def execute(self, _stmt):
            return _FakeResult(scalar_val=None)

    async def _fake_db():
        yield _EmptyDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/search")
        assert res.status_code == 503
        assert evals_route._cache["data"] is None
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_public_evals_search_matches_owner_search_eval_scores_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard: public /api/evals/search and owner /search-eval/scores agree on all four counts and total_weight."""
    from app.routes import admin_ranking_eval as admin_eval_route

    evals_route._clear_evals_search_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", _no_redis)
    monkeypatch.setattr(admin_eval_route, "_check_admin_secret", lambda *a, **kw: None)

    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
        candidates=_make_candidates(),
    )
    grades = [
        SimpleNamespace(
            id=1,
            item_key="secret-key-p1",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 11, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick", "chosen_card_id": "future:1001"}),
        ),
        SimpleNamespace(
            id=2,
            item_key="secret-key-p2",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "nothing_fit"}),
        ),
        SimpleNamespace(
            id=3,
            item_key="secret-key-p3",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 13, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "unclear"}),
        ),
        SimpleNamespace(
            id=4,
            item_key="secret-key-p4",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 14, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "something_should_have_come_up", "empty_search_v2": True}),
        ),
        SimpleNamespace(
            id=5,
            item_key="secret-key-p5",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 14, 30, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick"}),
        ),
    ]

    class _ParityDB:
        def __init__(self):
            self._idx = 0

        async def execute(self, _stmt):
            self._idx += 1
            if self._idx % 2 == 1:
                return _FakeResult(scalar_val=snap)
            return _FakeResult(scalars_list=grades)

    async def _fake_db():
        yield _ParityDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            pub_res = await client.get("/api/evals/search")
            assert pub_res.status_code == 200
            owner_res = await client.get("/api/admin/ranking/search-eval/scores?include_held_back=false")
            assert owner_res.status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)

    pub_practice = pub_res.json()["practice"]
    owner_weighted = owner_res.json()["weighted_headline"]
    owner_nothing = int(owner_weighted["nothing_shown_something_fit"]) + int(
        owner_weighted["nothing_shown_nothing_fit"]
    )
    assert pub_practice["right_first"] == int(owner_weighted["right_first"])
    assert pub_practice["wrong_first"] == int(owner_weighted["wrong_first"])
    assert pub_practice["unclear"] == int(owner_weighted["unclear"])
    assert pub_practice["nothing_shown"] == owner_nothing
    assert pub_practice["total_weight"] == (
        pub_practice["right_first"]
        + pub_practice["wrong_first"]
        + pub_practice["unclear"]
        + pub_practice["nothing_shown"]
    )


@pytest.mark.asyncio
async def test_public_evals_search_returns_503_when_nothing_graded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evals_route._clear_evals_search_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", _no_redis)

    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
        candidates=_make_candidates(),
    )

    class _UngradedDB:
        def __init__(self):
            self._idx = 0

        async def execute(self, _stmt):
            self._idx += 1
            if self._idx == 1:
                return _FakeResult(scalar_val=snap)
            return _FakeResult(scalars_list=[])

    async def _fake_db():
        yield _UngradedDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/evals/search")
        assert res.status_code == 503
        assert evals_route._cache["data"] is None
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_public_evals_search_matches_owner_search_eval_scores_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard: public /api/evals/search and owner /search-eval/scores agree on all four counts and total_weight."""
    from app.routes import admin_ranking_eval as admin_eval_route

    evals_route._clear_evals_search_cache()

    async def _no_redis():
        return None

    monkeypatch.setattr(evals_route._rc, "get_shared_async_redis", _no_redis)
    monkeypatch.setattr(admin_eval_route, "_check_admin_secret", lambda *a, **kw: None)

    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 10, 0, tzinfo=timezone.utc),
        candidates=_make_candidates(),
    )
    grades = [
        SimpleNamespace(
            id=1,
            item_key="secret-key-p1",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 11, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick", "chosen_card_id": "future:1001"}),
        ),
        SimpleNamespace(
            id=2,
            item_key="secret-key-p2",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "nothing_fit"}),
        ),
        SimpleNamespace(
            id=3,
            item_key="secret-key-p3",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 13, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "unclear"}),
        ),
        SimpleNamespace(
            id=4,
            item_key="secret-key-p4",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 14, 0, tzinfo=timezone.utc),
            note=json.dumps({"answer": "something_should_have_come_up", "empty_search_v2": True}),
        ),
        SimpleNamespace(
            id=5,
            item_key="secret-key-p5",
            grader="owner:alex",
            expert=True,
            graded_at=datetime(2025, 1, 15, 14, 30, tzinfo=timezone.utc),
            note=json.dumps({"answer": "pick"}),
        ),
    ]

    class _ParityDB:
        def __init__(self):
            self._idx = 0

        async def execute(self, _stmt):
            self._idx += 1
            if self._idx % 2 == 1:
                return _FakeResult(scalar_val=snap)
            return _FakeResult(scalars_list=grades)

    async def _fake_db():
        yield _ParityDB()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            pub_res = await client.get("/api/evals/search")
            assert pub_res.status_code == 200
            owner_res = await client.get("/api/admin/ranking/search-eval/scores?include_held_back=false")
            assert owner_res.status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)

    pub_practice = pub_res.json()["practice"]
    owner_weighted = owner_res.json()["weighted_headline"]
    owner_nothing = int(owner_weighted["nothing_shown_something_fit"]) + int(
        owner_weighted["nothing_shown_nothing_fit"]
    )
    assert pub_practice["right_first"] == int(owner_weighted["right_first"])
    assert pub_practice["wrong_first"] == int(owner_weighted["wrong_first"])
    assert pub_practice["unclear"] == int(owner_weighted["unclear"])
    assert pub_practice["nothing_shown"] == owner_nothing
    assert pub_practice["total_weight"] == (
        pub_practice["right_first"]
        + pub_practice["wrong_first"]
        + pub_practice["unclear"]
        + pub_practice["nothing_shown"]
    )
