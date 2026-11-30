"""#11937: /grade/size-pairs — 100 frozen blind "Which of these two is bigger?" checks."""

from __future__ import annotations

from datetime import datetime, timezone
import inspect
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import app.routes.admin_ranking_eval as admin
from app.models.models import RankingGrade


def _request(grader: str | None = None) -> Request:
    headers = []
    if grader:
        headers.append((b"x-grader-name", grader.encode("utf-8")))
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers, "query_string": b""})


class FakeDB:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.added = []
        self.statements = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        sql = str(stmt)
        if sql.lstrip().upper().startswith("SELECT RANKING_GRADES.ITEM_KEY") and self.rows:
            # get_size_pairs selects RankingGrade.item_key
            items = [r.item_key for r in self.rows if r.surface == admin.SURFACE_SIZE_PAIRS]
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: items))
        rows = list(self.rows)
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        pass


SAMPLE_DATA = {
    "slate_id": "size-pairs-v1",
    "version": "v1",
    "pass_threshold": 90,
    "pairs": [
        {
            "id": "sp-001",
            "index": 1,
            "kind": "game",
            "a": {"key": "event:1", "title": "Chiefs at Bills", "subtitle": "NFL", "size_score": 88.5},
            "b": {"key": "event:2", "title": "Mercyhurst at Wagner", "subtitle": "NCAA", "size_score": 12.0},
        },
        {
            "id": "sp-002",
            "index": 2,
            "kind": "team",
            "a": {"key": "team:1", "title": "Los Angeles Lakers", "subtitle": "NBA", "size_score": 76.0},
            "b": {"key": "team:2", "title": "Siena Saints", "subtitle": "NCAA", "size_score": 18.0},
        },
        {
            "id": "sp-003",
            "index": 3,
            "kind": "market",
            "a": {"key": "market:1", "title": "Presidential Winner", "subtitle": "Politics", "size_score": 91.0},
            "b": {"key": "market:2", "title": "Local City Council", "subtitle": "Politics", "size_score": 9.0},
        },
    ],
}


@pytest.fixture
def wired(monkeypatch, tmp_path):
    monkeypatch.setattr(admin, "_check_admin_secret", lambda *a, **k: True)
    path = tmp_path / "size_pairs_v1.json"
    path.write_text(json.dumps(SAMPLE_DATA))
    monkeypatch.setattr(admin, "SIZE_PAIRS_PATH", path)
    return path


async def test_size_pairs_response_strips_scores_and_keys(wired):
    out = await admin.get_size_pairs(_request(), slate="size-pairs-v1", secret=None, db=FakeDB())
    assert out["slate_id"] == "size-pairs-v1"
    assert out["pass_threshold"] == 90
    assert len(out["pairs"]) == 3
    raw = json.dumps(out)
    for forbidden in ("size_score", "88.5", "12.0", "event:1", "team:2", "market:1"):
        assert forbidden not in raw


async def test_size_pairs_resumes_skipping_graded_ids_from_header(wired):
    prior = RankingGrade(
        id=1,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Alex",
        expert=True,
        position=1,
        item_key="size-pair:sp-001",
        grade="shareable",
        graded_at=datetime.now(timezone.utc),
    )
    out = await admin.get_size_pairs(
        _request(grader="Alex"),
        slate="size-pairs-v1",
        secret=None,
        db=FakeDB(rows=[prior]),
    )
    assert out["graded_ids"] == ["sp-001"]


async def test_post_size_pair_pick_stores_lossless_meaning_and_rejects_repeat(wired):
    db = FakeDB()
    left_is_a = admin.size_pair_a_on_left("size-pairs-v1", "sp-001")
    choice = "left" if left_is_a else "right"
    res = await admin.post_size_pair_pick(
        admin.SizePairPickIn(
            slate_id="size-pairs-v1",
            pair_id="sp-001",
            grader="Alex",
            choice=choice,
        ),
        _request(),
        secret=None,
        db=db,
    )
    assert res == {"status": "ok", "pair_id": "sp-001"}
    assert len(db.added) == 1
    row = db.added[0]
    assert row.surface == admin.SURFACE_SIZE_PAIRS
    assert row.grade == admin._SIZE_PAIR_TO_DB_GRADE["a"]
    assert row.item_key == "size-pair:sp-001"

    # Repeat for same pair and grader returns 409
    db2 = FakeDB(rows=[row])
    with pytest.raises(HTTPException) as exc:
        await admin.post_size_pair_pick(
            admin.SizePairPickIn(
                slate_id="size-pairs-v1",
                pair_id="sp-001",
                grader="Alex",
                choice="same",
            ),
            _request(),
            secret=None,
            db=db2,
        )
    assert exc.value.status_code == 409


async def test_get_size_pair_picks_scores_agreement_and_pass_threshold(wired):
    r1 = RankingGrade(
        id=1,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Alex",
        expert=True,
        position=1,
        item_key="size-pair:sp-001",
        grade=admin._SIZE_PAIR_TO_DB_GRADE["a"],
        graded_at=datetime.now(timezone.utc),
    )
    r2 = RankingGrade(
        id=2,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Alex",
        expert=True,
        position=2,
        item_key="size-pair:sp-002",
        grade=admin._SIZE_PAIR_TO_DB_GRADE["b"],  # disagrees: a > b
        graded_at=datetime.now(timezone.utc),
    )
    out = await admin.get_size_pair_picks(
        _request(),
        slate_id="size-pairs-v1",
        days=30,
        secret=None,
        db=FakeDB(rows=[r1, r2]),
    )
    assert out["summary"]["graded_count"] == 2
    assert out["summary"]["agree_count"] == 1
    assert out["summary"]["disagree_count"] == 1
    assert out["summary"]["passes"] is False
    assert out["summary"]["by_grader"]["Alex"]["agree_count"] == 1


def test_get_grades_excludes_surface_size_pairs():
    src = inspect.getsource(admin.get_grades)
    assert "RankingGrade.surface != SURFACE_SIZE_PAIRS" in src


def test_frozen_size_pairs_v1_dataset_invariants():
    data = admin.load_size_pairs()
    assert data.get("slate_id") == "size-pairs-v1"
    assert data.get("pass_threshold") == 90
    pairs = data.get("pairs") or []
    assert len(pairs) == 100
    kinds = {"game": 0, "team": 0, "market": 0}
    seen_ids = set()
    for i, p in enumerate(pairs, start=1):
        assert p["index"] == i
        assert p["id"] not in seen_ids
        seen_ids.add(p["id"])
        kinds[p["kind"]] += 1
        assert float(p["a"]["size_score"]) != float(p["b"]["size_score"])
        assert p["a"]["title"] and p["b"]["title"]
    assert kinds == {"game": 40, "team": 30, "market": 30}
