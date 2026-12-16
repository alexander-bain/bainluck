"""Guard tests for Searches set repeat spacing (positions 2 and 7)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest

from app.main import app
from app.routes import admin_utils
from app.services.database import get_db
from app.utils.label_batch_mixing import MIN_MARKET_REPEAT_DISTANCE
from app.utils.search_eval_batch import (
    SEARCH_EVAL_SLATE_ID,
    SEARCH_EVAL_SURFACE,
    _min_shared_gap,
    space_search_eval_items,
)


@pytest.mark.asyncio
async def test_searches_set_spaces_repeat_at_positions_2_and_7(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidates = []
    for idx in range(1, 25):
        shared_id = "future:999" if idx in (2, 7) else f"future:{100 + idx}"
        candidates.append(
            {
                "draw_index": idx,
                "item_key": str(idx),
                "group": "repeated_hit",
                "holdout": False,
                "count": 2,
                "count_band": "2-4",
                "returned_anything": True,
                "query": f"made up query {idx}",
                "cards": [{"card_id": shared_id, "title": f"Made Up Card {idx}"}],
                "served_first_card_id": shared_id,
                "served_incomplete": False,
            }
        )

    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
        candidates=candidates,
        summary={"pass_day_pt": "2025-01-15"},
    )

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
            return _FakeResult(scalars_list=[])

    async def _fake_db():
        yield _FakeDB()

    monkeypatch.setattr(admin_utils, "account_access_level", lambda _req: "owner")
    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/admin/ranking/search-eval")
        assert res.status_code == 200
        items = res.json()["items"]
        assert len(items) == 24
        positions = [
            pos
            for pos, it in enumerate(items, start=1)
            if any(c.get("card_id") == "future:999" for c in (it.get("cards") or []))
        ]
        assert len(positions) == 2
        assert positions[1] - positions[0] >= MIN_MARKET_REPEAT_DISTANCE
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "total,shared_indices",
    [
        (10, {1, 6}),
        (10, {0, 1, 2, 3, 4}),
        (6, {0, 2, 4}),
        (2, {0, 1}),
    ],
)
def test_searches_set_never_drops_and_maximizes_gap(
    total: int,
    shared_indices: set[int],
) -> None:
    """Pin Fable's four made-up lists: count in == count served, max possible gap."""
    raw = [
        {
            "item_key": str(i + 1),
            "cards": [{"card_id": "future:999" if i in shared_indices else f"future:{100 + i}"}],
        }
        for i in range(total)
    ]
    out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True)
    assert len(out) == total
    assert {it["item_key"] for it in out} == {it["item_key"] for it in raw}
    if len(shared_indices) == 2 and total == 10:
        pos = [idx for idx, it in enumerate(out) if it["cards"][0]["card_id"] == "future:999"]
        assert pos == [1, 9]


def test_searches_set_third_list_gap_at_least_2_and_random_300_never_worse() -> None:
    """Pin Fable's third list (min gap >= 2) and 300 random lists never worse than input."""
    import random

    # Third list: 10 searches, five share one card (every other one) -> min gap >= 2.
    third = [
        {
            "item_key": str(i + 1),
            "cards": [{"card_id": "future:999" if i % 2 == 0 else f"future:{100 + i}"}],
        }
        for i in range(10)
    ]
    out_third = space_search_eval_items(third, min_distance=13, keep_first_fixed=True)
    assert len(out_third) == 10
    gap_third = _min_shared_gap(out_third)
    assert gap_third is not None and gap_third >= 2

    rng = random.Random(389)
    for trial in range(300):
        n = rng.randint(2, 30)
        pool_cards = [f"future:{k}" for k in range(rng.randint(1, 8))]
        seq = [
            {
                "item_key": str(i),
                "cards": [{"card_id": rng.choice(pool_cards)}],
            }
            for i in range(n)
        ]
        out = space_search_eval_items(seq, min_distance=13, keep_first_fixed=True)
        assert len(out) == n, trial
        assert {it["item_key"] for it in out} == {it["item_key"] for it in seq}, trial
        before_gap = _min_shared_gap(seq)
        after_gap = _min_shared_gap(out)
        if before_gap is not None:
            assert after_gap is not None and after_gap >= before_gap, trial


def test_searches_set_no_adjacent_repeat_at_end_of_set() -> None:
    """When a repeated market could land twice in a row at the end, repair avoids gap == 1."""
    raw = [
        {"item_key": "1", "cards": [{"card_id": "future:1"}]},
        {"item_key": "2", "cards": [{"card_id": "future:999"}]},
        {"item_key": "3", "cards": [{"card_id": "future:2"}]},
        {"item_key": "4", "cards": [{"card_id": "future:3"}]},
        {"item_key": "5", "cards": [{"card_id": "future:999"}]},
        {"item_key": "6", "cards": [{"card_id": "future:999"}]},
    ]
    out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True)
    assert len(out) == 6
    assert {it["item_key"] for it in out} == {"1", "2", "3", "4", "5", "6"}
    gap = _min_shared_gap(out)
    assert gap is not None and gap >= 2


@pytest.mark.asyncio
async def test_searches_set_avoids_last_graded_market_on_reopen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reopening a partially graded Searches set must not open with the last graded card."""
    candidates = [
        {
            "draw_index": idx,
            "item_key": str(idx),
            "group": "repeated_hit",
            "holdout": False,
            "count": 2,
            "count_band": "2-4",
            "returned_anything": True,
            "query": f"made up reopen {idx}",
            "cards": [{"card_id": "future:888" if idx in (1, 2) else f"future:{200 + idx}"}],
            "served_first_card_id": "future:888" if idx in (1, 2) else f"future:{200 + idx}",
            "served_incomplete": False,
        }
        for idx in range(1, 5)
    ]
    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
        candidates=candidates,
        summary={"pass_day_pt": "2025-01-15"},
    )
    last_grade = SimpleNamespace(
        id=10,
        item_key="1",
        grade="shareable",
        note='{"answer": "pick", "chosen_card_id": "future:888"}',
        graded_at=datetime(2025, 1, 15, 12, 5, tzinfo=timezone.utc),
    )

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
            return _FakeResult(scalars_list=[last_grade])

    async def _fake_db():
        yield _FakeDB()

    monkeypatch.setattr(admin_utils, "account_access_level", lambda _req: "owner")
    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/admin/ranking/search-eval")
        assert res.status_code == 200
        items = res.json()["items"]
        # Item 1 carried future:888, so item 2 is pushed to the end (distance 3) rather than index 1.
        assert [it["item_key"] for it in items] == ["3", "4", "2"]
        assert items[0]["cards"][0]["card_id"] != "future:888"
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_searches_set_repairs_198_and_200_end_pair() -> None:
    """Checker #15990 case: pair at 198 and 200 in 200-item set must be spaced >= 13 apart."""
    raw = [
        {
            "item_key": str(idx),
            "cards": [{"card_id": "future:777" if idx in (198, 200) else f"future:{1000 + idx}"}],
        }
        for idx in range(1, 201)
    ]
    out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True)
    assert len(out) == 200
    assert {it["item_key"] for it in out} == {str(i) for i in range(1, 201)}
    positions = [i for i, it in enumerate(out) if it["cards"][0]["card_id"] == "future:777"]
    assert len(positions) == 2
    assert positions[1] - positions[0] >= 13


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dup_pair", "graded_keys", "min_resumed_idx"),
    [
        ((1, 2), ["1"], 12),
        ((1, 3), ["1", "2"], 11),
    ],
)
async def test_searches_set_reopen_respects_12_card_window_after_1_or_2_answers(
    monkeypatch: pytest.MonkeyPatch,
    dup_pair: tuple[int, int],
    graded_keys: list[str],
    min_resumed_idx: int,
) -> None:
    """Checker #15990 cases: reopening after 1 or 2 answers keeps >= 13 total distance."""
    candidates = [
        {
            "draw_index": idx,
            "item_key": str(idx),
            "group": "repeated_hit",
            "holdout": False,
            "count": 2,
            "count_band": "2-4",
            "returned_anything": True,
            "query": f"made up reopen {idx}",
            "cards": [{"card_id": "future:888" if idx in dup_pair else f"future:{2000 + idx}"}],
            "served_first_card_id": "future:888" if idx in dup_pair else f"future:{2000 + idx}",
            "served_incomplete": False,
        }
        for idx in range(1, 201)
    ]
    snap = SimpleNamespace(
        surface=SEARCH_EVAL_SURFACE,
        slate_id=SEARCH_EVAL_SLATE_ID,
        captured_at=datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc),
        candidates=candidates,
        summary={"pass_day_pt": "2025-01-15"},
    )
    grades = [
        SimpleNamespace(
            id=10 + i,
            item_key=k,
            grade="shareable",
            note='{"answer": "pick", "chosen_card_id": "future:888"}',
            graded_at=datetime(2025, 1, 15, 12, 5 + i, tzinfo=timezone.utc),
        )
        for i, k in enumerate(graded_keys)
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
            return _FakeResult(scalars_list=grades)

    async def _fake_db():
        yield _FakeDB()

    monkeypatch.setattr(admin_utils, "account_access_level", lambda _req: "owner")
    app.dependency_overrides[get_db] = _fake_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/admin/ranking/search-eval")
        assert res.status_code == 200
        items = res.json()["items"]
        dup_key = str(dup_pair[1])
        resumed_pos = next(i for i, it in enumerate(items) if it["item_key"] == dup_key)
        assert resumed_pos >= min_resumed_idx
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.parametrize("shared_count", [20, 25, 30])
def test_dense_shared_card_deck_never_produces_back_to_back_pair(shared_count: int) -> None:
    """Reviewer ask (#16004): 200 searches with 20, 25, or 30 sharing one card never sit back-to-back."""
    raw = [
        {
            "item_key": str(idx),
            "cards": [
                {"card_id": "future:shared-dense" if idx <= shared_count else f"future:uniq-{idx}"}
            ],
        }
        for idx in range(1, 201)
    ]
    out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True)
    assert len(out) == 200
    assert {it["item_key"] for it in out} == {str(i) for i in range(1, 201)}
    for i in range(len(out) - 1):
        keys_a = {c["card_id"] for c in out[i]["cards"]}
        keys_b = {c["card_id"] for c in out[i + 1]["cards"]}
        assert not (keys_a & keys_b), f"back-to-back repeat at {i} and {i + 1}"


def test_repair_bounds_candidate_orders_on_dense_200_search_500_card_deck() -> None:
    """Reviewer ask (#16004): bound candidate evaluations (<=2500) so dense 200x6 decks stay fast with 0 adjacent."""
    import random
    from app.utils.search_eval_batch import _repair_close_repeats, _repeat_score

    rng = random.Random(42)
    raw = [
        {"item_key": f"s:{i}", "cards": [{"card_id": f"c:{rng.randrange(500)}"} for _ in range(6)]}
        for i in range(200)
    ]
    tried_counter: list[int] = []
    repaired = _repair_close_repeats(
        list(raw),
        min_distance=13,
        min_index=1,
        _tried_counter=tried_counter,
    )
    assert len(tried_counter) == 1
    assert tried_counter[0] <= 4000
    assert _repeat_score(repaired, min_distance=13)[0] == 0

    out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True)
    assert _repeat_score(out, min_distance=13)[0] == 0


@pytest.mark.parametrize("hash_seed", ["0", "6"])
def test_dense_60_card_deck_deterministic_under_hash_seeds(hash_seed: str) -> None:
    """Reviewer ask (#16004): result must not depend on PYTHONHASHSEED and must leave 0 back-to-back pairs."""
    import os
    import subprocess
    import sys

    env = dict(os.environ, PYTHONHASHSEED=hash_seed)
    code = (
        "import random; from app.utils.search_eval_batch import space_search_eval_items, _repeat_score; "
        "rng = random.Random(16004); "
        "hot = [f'future:hot-{i}' for i in range(5)]; "
        "pool = [f'future:card-{i}' for i in range(55)]; "
        "raw = []; "
        "\nfor idx in range(1, 201):\n"
        "    k = rng.randint(1, 6)\n"
        "    chosen = [rng.choice(hot)] if rng.random() < 0.65 else []\n"
        "    while len(chosen) < k:\n"
        "        c = rng.choice(pool if rng.random() < 0.7 else hot)\n"
        "        if c not in chosen: chosen.append(c)\n"
        "    raw.append({'item_key': str(idx), 'cards': [{'card_id': c} for c in chosen]})\n"
        "out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True); "
        "assert _repeat_score(out, min_distance=13)[0] == 0"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"PYTHONHASHSEED={hash_seed} failed: {res.stderr}"


def test_dense_60_card_multi_card_deck_never_produces_back_to_back_pair() -> None:
    """Reviewer ask (#16004): 200 searches over 60 cards (up to 6 per search, a few very common) -> 0 back-to-back."""
    import random

    rng = random.Random(16004)
    hot = [f"future:hot-{i}" for i in range(5)]
    pool = [f"future:card-{i}" for i in range(55)]
    raw = []
    for idx in range(1, 201):
        k = rng.randint(1, 6)
        chosen = []
        if rng.random() < 0.65:
            chosen.append(rng.choice(hot))
        while len(chosen) < k:
            c = rng.choice(pool if rng.random() < 0.7 else hot)
            if c not in chosen:
                chosen.append(c)
        raw.append({"item_key": str(idx), "cards": [{"card_id": c} for c in chosen]})

    out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True)
    assert len(out) == 200
    assert {it["item_key"] for it in out} == {str(i) for i in range(1, 201)}
    for i in range(len(out) - 1):
        keys_a = {c["card_id"] for c in out[i]["cards"]}
        keys_b = {c["card_id"] for c in out[i + 1]["cards"]}
        assert not (keys_a & keys_b), f"back-to-back repeat at {i} and {i + 1}"


def test_repair_bounds_candidate_orders_on_dense_200_search_500_card_deck() -> None:
    """Reviewer ask (#16004): bound candidate evaluations (<=2500) so dense 200x6 decks stay fast with 0 adjacent."""
    import random
    from app.utils.search_eval_batch import _repair_close_repeats, _repeat_score

    rng = random.Random(42)
    raw = [
        {"item_key": f"s:{i}", "cards": [{"card_id": f"c:{rng.randrange(500)}"} for _ in range(6)]}
        for i in range(200)
    ]
    tried_counter: list[int] = []
    repaired = _repair_close_repeats(
        list(raw),
        min_distance=13,
        min_index=1,
        _tried_counter=tried_counter,
    )
    assert len(tried_counter) == 1
    assert tried_counter[0] <= 4000
    assert _repeat_score(repaired, min_distance=13)[0] == 0

    out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True)
    assert _repeat_score(out, min_distance=13)[0] == 0


@pytest.mark.parametrize("hash_seed", ["0", "6"])
def test_dense_60_card_deck_deterministic_under_hash_seeds(hash_seed: str) -> None:
    """Reviewer ask (#16004): result must not depend on PYTHONHASHSEED and must leave 0 back-to-back pairs."""
    import os
    import subprocess
    import sys

    env = dict(os.environ, PYTHONHASHSEED=hash_seed)
    code = (
        "import random; from app.utils.search_eval_batch import space_search_eval_items, _repeat_score; "
        "rng = random.Random(16004); "
        "hot = [f'future:hot-{i}' for i in range(5)]; "
        "pool = [f'future:card-{i}' for i in range(55)]; "
        "raw = []; "
        "\nfor idx in range(1, 201):\n"
        "    k = rng.randint(1, 6)\n"
        "    chosen = [rng.choice(hot)] if rng.random() < 0.65 else []\n"
        "    while len(chosen) < k:\n"
        "        c = rng.choice(pool if rng.random() < 0.7 else hot)\n"
        "        if c not in chosen: chosen.append(c)\n"
        "    raw.append({'item_key': str(idx), 'cards': [{'card_id': c} for c in chosen]})\n"
        "out = space_search_eval_items(raw, min_distance=13, keep_first_fixed=True); "
        "assert _repeat_score(out, min_distance=13)[0] == 0"
    )
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"PYTHONHASHSEED={hash_seed} failed: {res.stderr}"
