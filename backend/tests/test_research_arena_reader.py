"""Private, in-memory fixtures for the Arena adapter. No real turns or credentials."""

from contextlib import closing
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.ranking import grades, arena
from tools.research_loop.reconcile import reconcile_all_grades


def turn(i=0, uid=1):
    duel = f"turn_{uid}_{i}"
    vote = list(arena.SLOTS)[i % 4]
    return dict(
        surface=arena.SURFACE,
        position=1,
        grader="same",
        expert=False,
        item_key="1:2",
        slate_id=duel,
        grade=arena.SLOTS[vote],
        graded_at="2001-02-03T00:00:00Z",
        served_card=dict(
            card_a_id=1,
            card_b_id=2,
            duel_id=duel,
            user_id=uid,
            card_a_title="Alpha",
            card_b_title="Beta",
            guess_a=22,
            guess_b="Second",
            actual_a=19,
            actual_b=55,
            surprise_a=3,
            surprise_b=10,
            issue_tags=["too_niche"],
            is_check=i == 2,
            revised=i == 3,
            verdict=vote,
            play_ms=2500,
        ),
    )


def save(tmp_path, doc):
    p = tmp_path / "rows.json"
    p.write_text(json.dumps(doc))
    return reconcile_all_grades(
        tmp_path / "wh", tmp_path / "missing", sources_config={"ranking_grades": p}
    )


def test_40_duels_mixed_round_trip(tmp_path):
    turns = [turn(i, u) for u in range(1, 3) for i in range(20)]
    docs = grades.export_documents(turns)
    assert len(docs) == 40 and len({d["grader"] for d in docs}) == 2
    assert not grades.export_documents(turns, adults_only=True)
    for d, r in zip(docs, turns, strict=True):
        assert not grades.validate_grades(d)
        assert d["items"][0]["served_card"] == r["served_card"]
        assert d["items"][0]["grade"] == r["served_card"]["verdict"]
    discover = dict(
        surface="discover",
        position=1,
        grader="same",
        expert=True,
        item_key="item",
        slate_id="slate",
        grade="interesting",
        graded_at="2001-02-03T00:00:00Z",
    )
    raw = [dict(r, shown=r["served_card"]) for r in turns]
    for r in raw:
        r.pop("served_card")
    mixed = save(tmp_path, {"grades": [discover, *raw]})
    assert (
        mixed["sources_loaded"][arena.SURFACE] == 40 and mixed["total_rows_loaded"] == 1
    )
    save(tmp_path, docs[0])
    with closing(sqlite3.connect(tmp_path / "wh")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM unified_judgments").fetchone() == (1,)
        assert conn.execute(
            "SELECT COUNT(DISTINCT grader_key) FROM arena_turns_v1"
        ).fetchone() == (2,)
        assert dict(
            conn.execute("SELECT verdict,COUNT(*) FROM arena_turns_v1 GROUP BY verdict")
        ) == dict.fromkeys(arena.SLOTS, 10)
    revised = turn()
    revised["served_card"].update(revised=True, verdict="b_better")
    with pytest.raises(ValueError, match="Conflicting"):
        save(tmp_path, {"grades": [revised]})
    revised["graded_at"] = "2001-02-03T00:00:01Z"
    save(tmp_path, {"grades": [revised]})
    with closing(sqlite3.connect(tmp_path / "wh")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM arena_turns_v1").fetchone() == (41,)


@pytest.mark.parametrize(
    "change",
    [
        dict(grade="great"),
        dict(item_key="2:1"),
        dict(served_card=None),
        dict(slate_id="foreign"),
        dict(verdict="b_better"),
    ],
)
def test_no_direction_inference_or_mismatched_envelopes(tmp_path, change):
    row = dict(turn(), **change)
    with pytest.raises(ValueError):
        grades.export_documents([row])
    with pytest.raises(ValueError):
        save(tmp_path, dict(grades=[row]))


def test_explicit_private_cli_only(tmp_path, monkeypatch):
    row = turn()

    def read(url):
        assert "include_served_card=true" in url
        return {"grades": [row]}

    monkeypatch.setattr(grades, "_admin_get", read)
    args = ["export", "--surface", arena.SURFACE]
    with pytest.raises(SystemExit):
        grades.main(args)
    assert grades.main(args + ["--out", str(tmp_path)]) == 0
    [doc] = tmp_path.glob("*.json")
    assert not doc.stat().st_mode & 0o077
    assert not grades.validate_grades(json.loads(doc.read_text()))
    assert grades.main(args + ["--out", str(tmp_path)]) == 0
    assert len(list(tmp_path.glob("*.json"))) == 1
    row["graded_at"] = "2001-02-03T00:01:00Z"
    row["served_card"].update(verdict="b_better", revised=True)
    assert grades.main(args + ["--out", str(tmp_path)]) == 0
    assert len(list(tmp_path.glob("*.json"))) == 2
