"""#11937: /grade/size-pairs — 100 frozen blind "Which of these two is bigger?" checks."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
        self.committed = False

    async def execute(self, stmt):
        self.statements.append(stmt)
        params = stmt.compile().params
        rows = list(self.rows)
        if "surface_1" in params:
            rows = [r for r in rows if r.surface == params["surface_1"]]
        if "slate_id_1" in params:
            rows = [r for r in rows if r.slate_id == params["slate_id_1"]]
        if "item_key_1" in params:
            rows = [r for r in rows if r.item_key == params["item_key_1"]]
        if "lower_1" in params:
            rows = [r for r in rows if str(r.grader).lower() == str(params["lower_1"]).lower()]
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    def add(self, row):
        self.added.append(row)
        self.rows.append(row)

    async def commit(self):
        self.committed = True


SAMPLE_DATA = {
    "slate_id": "size-pairs-v1",
    "version": "v1",
    "pass_threshold": 90,
    "pairs": [
        {
            "id": "sp-001",
            "index": 1,
            "kind": "game",
            "a": {
                "key": "event:1",
                "title": "Chiefs at Bills",
                "subtitle": "NFL",
                "meta": {"sport_key": "americanfootball_nfl"},
                "size_score": 88.5,
            },
            "b": {
                "key": "event:2",
                "title": "Mercyhurst at Wagner",
                "subtitle": "International Basketball",
                "meta": {"sport_key": "basketball_other"},
                "size_score": 12.0,
            },
        },
        {
            "id": "sp-002",
            "index": 2,
            "kind": "team",
            "a": {"key": "team:1", "title": "Los Angeles Lakers", "subtitle": "NBA", "size_score": 76.0},
            "b": {"key": "team:2", "title": "Siena Saints", "subtitle": "NCAA", "size_score": 70.1},
        },
        {
            "id": "sp-003",
            "index": 3,
            "kind": "market",
            "a": {"key": "market:1", "title": "Presidential Winner", "subtitle": "Politics", "size_score": 91.0},
            "b": {"key": "market:2", "title": "Local City Council", "subtitle": "Politics", "size_score": 79.0},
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


async def test_size_pairs_response_strips_scores_keys_and_catchall_intl_label(wired):
    out = await admin.get_size_pairs(_request(), slate="size-pairs-v1", secret=None, db=FakeDB())
    assert out["slate_id"] == "size-pairs-v1"
    assert out["pass_threshold"] == 90
    assert len(out["pairs"]) == 3
    raw = json.dumps(out)
    for forbidden in ("size_score", "88.5", "12.0", "event:1", "team:2", "market:1", "International Basketball"):
        assert forbidden not in raw
    p1 = out["pairs"][0]
    subtitles = {p1["left"]["subtitle"], p1["right"]["subtitle"]}
    assert subtitles == {"NFL", "Basketball"}


async def test_size_pairs_resumes_skipping_graded_ids_from_header(wired):
    prior = RankingGrade(
        id=1,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Casey",
        expert=True,
        position=1,
        item_key="size-pair:sp-001",
        grade="shareable",
        graded_at=datetime.now(timezone.utc),
    )
    out = await admin.get_size_pairs(
        _request(grader="Casey"),
        slate="size-pairs-v1",
        secret=None,
        db=FakeDB(rows=[prior]),
    )
    assert out["graded_ids"] == ["sp-001"]
    assert out["last_graded_id"] == "sp-001"


async def test_post_size_pair_pick_stores_lossless_meaning_and_rejects_repeat(wired):
    db = FakeDB()
    left_is_a = admin.size_pair_a_on_left("size-pairs-v1", "sp-001")
    choice = "left" if left_is_a else "right"
    res = await admin.post_size_pair_pick(
        admin.SizePairPickIn(
            slate_id="size-pairs-v1",
            pair_id="sp-001",
            grader="Casey",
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
                grader="Casey",
                choice="same",
            ),
            _request(),
            secret=None,
            db=db2,
        )
    assert exc.value.status_code == 409


async def test_undo_last_size_pair_pick_soft_retracts_only_latest_and_allows_repick(wired):
    now = datetime.now(timezone.utc)
    t1 = now - timedelta(minutes=2)
    t2 = now - timedelta(minutes=1)
    r1 = RankingGrade(
        id=1,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Casey",
        expert=True,
        position=1,
        item_key="size-pair:sp-001",
        grade=admin._SIZE_PAIR_TO_DB_GRADE["a"],
        graded_at=t1,
    )
    r2 = RankingGrade(
        id=2,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Casey",
        expert=True,
        position=2,
        item_key="size-pair:sp-002",
        grade=admin._SIZE_PAIR_TO_DB_GRADE["b"],
        graded_at=t2,
    )
    db = FakeDB(rows=[r1, r2])

    with pytest.raises(HTTPException) as exc:
        await admin.undo_last_size_pair_pick(
            admin.SizePairUndoIn(slate_id="size-pairs-v1", pair_id="sp-001", grader="Casey"),
            _request(),
            secret=None,
            db=db,
        )
    assert exc.value.status_code == 409

    res = await admin.undo_last_size_pair_pick(
        admin.SizePairUndoIn(slate_id="size-pairs-v1", pair_id="sp-002", grader="Casey"),
        _request(),
        secret=None,
        db=db,
    )
    assert res == {"status": "undone", "pair_id": "sp-002"}
    assert r2.surface == admin.SURFACE_SIZE_PAIRS_UNDONE

    deck_after = await admin.get_size_pairs(
        _request(grader="Casey"), slate="size-pairs-v1", secret=None, db=db
    )
    assert deck_after["graded_ids"] == ["sp-001"]
    assert deck_after["last_graded_id"] == "sp-001"

    repick = await admin.post_size_pair_pick(
        admin.SizePairPickIn(slate_id="size-pairs-v1", pair_id="sp-002", grader="Casey", choice="same"),
        _request(),
        secret=None,
        db=db,
    )
    assert repick == {"status": "ok", "pair_id": "sp-002"}


async def test_get_size_pair_picks_same_tolerance_disagreements_and_grader_filter(wired):
    # sp-001: 88.5 vs 12.0 -> "a" agrees
    # sp-002: 76.0 vs 70.1 (gap 5.9 <= 10.0) -> "same" AGREES and counts in same_count
    # sp-003: 91.0 vs 79.0 (gap 12.0 > 10.0) -> "same" DISAGREES and counts in same_count + disagreements
    r1 = RankingGrade(
        id=1,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Casey",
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
        grader="Casey",
        expert=True,
        position=2,
        item_key="size-pair:sp-002",
        grade=admin._SIZE_PAIR_TO_DB_GRADE["same"],
        graded_at=datetime.now(timezone.utc),
    )
    r3 = RankingGrade(
        id=3,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Casey",
        expert=True,
        position=3,
        item_key="size-pair:sp-003",
        grade=admin._SIZE_PAIR_TO_DB_GRADE["same"],
        graded_at=datetime.now(timezone.utc),
    )
    other = RankingGrade(
        id=4,
        slate_id="size-pairs-v1",
        surface=admin.SURFACE_SIZE_PAIRS,
        grader="Other",
        expert=True,
        position=1,
        item_key="size-pair:sp-001",
        grade=admin._SIZE_PAIR_TO_DB_GRADE["b"],
        graded_at=datetime.now(timezone.utc),
    )
    out = await admin.get_size_pair_picks(
        _request(),
        slate_id="size-pairs-v1",
        grader="casey",
        days=30,
        secret=None,
        db=FakeDB(rows=[r1, r2, r3, other]),
    )
    assert out["summary"]["graded_count"] == 3
    assert out["summary"]["agree_count"] == 2
    assert out["summary"]["disagree_count"] == 1
    assert out["summary"]["same_count"] == 2
    assert out["summary"]["passes"] is False
    assert out["summary"]["by_grader"]["Casey"]["same_count"] == 2
    assert len(out["disagreements"]) == 1
    d = out["disagreements"][0]
    assert d["pair_id"] == "sp-003"
    assert d["picked_title"] == "About the same"
    assert d["expected_title"] == "Presidential Winner"
    assert d["score_gap"] == 12.0

    # Exact tolerance edges around SIZE_PAIR_SAME_TOLERANCE (10.0)
    assert admin._score_size_pair_pick("same", 50.0, 40.0)[1] is True
    assert admin._score_size_pair_pick("same", 50.0, 39.9)[1] is False


def test_get_grades_excludes_surface_size_pairs():
    src = inspect.getsource(admin.get_grades)
    assert "RankingGrade.surface != SURFACE_SIZE_PAIRS" in src
    assert "RankingGrade.surface != SURFACE_SIZE_PAIRS_UNDONE" in src


def test_frozen_size_pairs_v1_dataset_invariants():
    from collections import Counter
    import re

    data = admin.load_size_pairs()
    assert data.get("slate_id") == "size-pairs-v1"
    assert data.get("pass_threshold") == 90
    assert re.fullmatch(r"[0-9a-f]{40}", str(data.get("scorer_commit") or ""))
    pairs = data.get("pairs") or []
    assert len(pairs) == 100
    kinds = {"game": 0, "team": 0, "market": 0}
    item_uses: Counter[str] = Counter()
    seen_ids = set()
    controls = 0
    for i, p in enumerate(pairs, start=1):
        assert p["index"] == i
        assert p["id"] not in seen_ids
        seen_ids.add(p["id"])
        kinds[p["kind"]] += 1
        a_score = float(p["a"]["size_score"])
        b_score = float(p["b"]["size_score"])
        assert a_score != b_score
        if abs(a_score - b_score) >= float(data.get("control_gap_threshold") or 25.0):
            controls += 1
        assert p["a"]["title"] and p["b"]["title"]
        item_uses[p["a"]["key"]] += 1
        item_uses[p["b"]["key"]] += 1
        assert admin._blind_size_subtitle(p["a"]) != "International Basketball"
        assert admin._blind_size_subtitle(p["b"]) != "International Basketball"
    assert kinds == {"game": 40, "team": 30, "market": 30}
    assert max(item_uses.values()) <= 2
    assert data.get("control_pairs_count") == controls
    assert data.get("non_control_pairs_count") == 100 - controls
    assert str(controls) in str(data.get("scoring_note") or "")


def test_frozen_size_pairs_v1_recomputes_every_score_from_stored_signals():
    from app.utils.size_score import GameSizeSignals, MarketSizeSignals, TeamSizeSignals, how_big_is_this

    data = admin.load_size_pairs()
    for p in data["pairs"]:
        kind = p["kind"]
        for side in ("a", "b"):
            item = p[side]
            sig = item["signals"]
            if kind == "game":
                recomputed = how_big_is_this(
                    GameSizeSignals(
                        sport_key=sig["sport_key"],
                        pregame_bookmaker_count=int(sig["pregame_bookmaker_count"]),
                        has_kalshi=bool(sig["has_kalshi"]),
                        has_polymarket=bool(sig["has_polymarket"]),
                        has_espn=bool(sig["has_espn"]),
                        home_team=str(sig.get("home_team") or ""),
                        away_team=str(sig.get("away_team") or ""),
                    ),
                    kind="game",
                )
            elif kind == "team":
                recomputed = how_big_is_this(
                    TeamSizeSignals(game_sizes=[float(x) for x in sig["game_sizes"]]),
                    kind="team",
                )
            else:
                recomputed = how_big_is_this(
                    MarketSizeSignals(
                        volume=sig.get("volume"),
                        volume_24h=sig.get("volume_24h"),
                        source_count=int(sig.get("source_count") or 1),
                    ),
                    kind="market",
                )
            assert recomputed == float(item["size_score"]), f"{p['id']} {side} drifted: {recomputed} != {item['size_score']}"


async def test_size_pairs_left_right_flip_keeps_bigger_item_blind_14093(monkeypatch):
    """#14093: both sides occur and the bigger item sits on either side <= 60/100 times."""
    monkeypatch.setattr(admin, "_check_admin_secret", lambda *a, **k: True)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    raw = admin.load_size_pairs()["pairs"]
    by_id = {p["id"]: p for p in raw}

    out = await admin.get_size_pairs(
        _request(),
        slate="size-pairs-v1",
        secret=None,
        db=FakeDB(),
    )
    served = out["pairs"]
    assert len(served) == 100

    a_on_left = 0
    a_on_right = 0
    bigger_on_left = 0
    bigger_on_right = 0
    for item in served:
        src = by_id[item["id"]]
        a_title = str(src["a"]["title"])
        b_title = str(src["b"]["title"])
        a_score = float(src["a"]["size_score"])
        b_score = float(src["b"]["size_score"])
        bigger_title = a_title if a_score > b_score else b_title

        left_title = item["left"]["title"]
        right_title = item["right"]["title"]
        if left_title == a_title and right_title == b_title:
            a_on_left += 1
        elif left_title == b_title and right_title == a_title:
            a_on_right += 1
        else:
            raise AssertionError(f"{item['id']} titles did not match pair a/b")

        if left_title == bigger_title:
            bigger_on_left += 1
        else:
            bigger_on_right += 1

    assert a_on_left > 0
    assert a_on_right > 0
    assert a_on_left + a_on_right == 100
    assert bigger_on_left <= 60
    assert bigger_on_right <= 60


async def test_get_size_pair_picks_exact_pass_threshold_90_passes_and_89_fails_14093(monkeypatch):
    """#14093: exactly 90/100 agreeing picks passes (>= 90), and 89/100 fails."""
    monkeypatch.setattr(admin, "_check_admin_secret", lambda *a, **k: True)
    pairs = admin.load_size_pairs()["pairs"]
    assert len(pairs) == 100
    now = datetime.now(timezone.utc)

    def _rows_with_agrees(target_agrees: int) -> list[RankingGrade]:
        rows: list[RankingGrade] = []
        for idx, p in enumerate(pairs):
            a_score = float(p["a"]["size_score"])
            b_score = float(p["b"]["size_score"])
            bigger = "a" if a_score > b_score else "b"
            smaller = "b" if bigger == "a" else "a"
            meaning = bigger if idx < target_agrees else smaller
            rows.append(
                RankingGrade(
                    id=idx + 1,
                    slate_id="size-pairs-v1",
                    surface=admin.SURFACE_SIZE_PAIRS,
                    grader="Casey",
                    expert=True,
                    position=int(p["index"]),
                    item_key=f"size-pair:{p['id']}",
                    grade=admin._SIZE_PAIR_TO_DB_GRADE[meaning],
                    graded_at=now,
                )
            )
        return rows

    pass_out = await admin.get_size_pair_picks(
        _request(),
        slate_id="size-pairs-v1",
        grader="Casey",
        days=30,
        secret=None,
        db=FakeDB(rows=_rows_with_agrees(90)),
    )
    assert pass_out["pass_threshold"] == 90
    assert pass_out["summary"]["graded_count"] == 100
    assert pass_out["summary"]["agree_count"] == 90
    assert pass_out["summary"]["passes"] is True
    assert pass_out["summary"]["by_grader"]["Casey"]["passes"] is True

    fail_out = await admin.get_size_pair_picks(
        _request(),
        slate_id="size-pairs-v1",
        grader="Casey",
        days=30,
        secret=None,
        db=FakeDB(rows=_rows_with_agrees(89)),
    )
    assert fail_out["summary"]["graded_count"] == 100
    assert fail_out["summary"]["agree_count"] == 89
    assert fail_out["summary"]["passes"] is False
    assert fail_out["summary"]["by_grader"]["Casey"]["passes"] is False
