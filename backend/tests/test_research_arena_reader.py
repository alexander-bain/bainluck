"""Private, in-memory fixtures for the Arena adapter. No real turns or credentials."""

from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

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


def test_multi_turn_cli_replay_with_structured_picks_and_revisions(
    tmp_path, monkeypatch
):
    from tools.research_loop.cli import _sources

    originals = [turn(i, uid=u) for u in (1, 2) for i in range(20)]
    for row in originals:
        row["served_card"]["guess_b"] = {"option_index": 1, "option_id": "opt_1"}
    revisions = deepcopy(originals)
    for i, row in enumerate(revisions):
        row["graded_at"] = "2001-02-03T00:02:00Z"
        row["served_card"].update(revised=True, guess_a=None, surprise_a=None)
        if i % 4 == 0:
            row["served_card"].update(actual_b=58, surprise_b=28)
        elif i % 4 == 1:
            # Same leader and structured selection, different score.
            row["served_card"].update(surprise_b=13)
        elif i % 4 == 2:
            # A changed selection alone legitimately changes the score.
            row["served_card"].update(guess_b={"option_id": "opt_0"}, surprise_b=0)

    out = tmp_path / "arena"
    # Both accounts use the same display name. Reverse the delivery order.
    data = [*revisions, *originals, originals[0]]
    monkeypatch.setattr(grades, "_admin_get", lambda url: {"grades": data})
    args = ["export", "--surface", arena.SURFACE, "--out", str(out)]
    assert grades.main(args) == 0
    assert len(list(out.glob("*.json"))) == 80
    cfg = tmp_path / "sources.json"
    cfg.write_text(json.dumps({"arena_dir": out.name}))

    def replay():
        return reconcile_all_grades(
            tmp_path / "wh", tmp_path / "missing", sources_config=_sources(cfg)
        )

    for _ in range(2):
        report = replay()
        assert report["total_rows_loaded"] == 0
        assert report["sources_loaded"][arena.SURFACE] == 40
        assert report["arena_history"] == dict(
            duels=40, observed_versions=80, changed_basis=20, unresolved_pick_mapping=0
        )
    with closing(sqlite3.connect(tmp_path / "wh")) as db:
        rows = db.execute("SELECT served_json FROM arena_turns_v1").fetchall()
        assert {s for (s,) in rows} == {
            json.dumps(r["served_card"], sort_keys=True) for r in data
        }
        assert db.execute("SELECT COUNT(*) FROM unified_judgments").fetchone() == (0,)

    # A changed file must prevent an otherwise valid new turn from committing.
    data.append(turn(21))
    assert grades.main(args) == 0
    path = next(out.glob("*.json"))
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Changed"):
        replay()
    with closing(sqlite3.connect(tmp_path / "wh")) as db:
        assert db.execute("SELECT COUNT(*) FROM arena_turns_v1").fetchone() == (80,)


def test_directory_rejects_unbound_inputs_and_conflicting_turns(tmp_path):
    with pytest.raises(ValueError, match="No Arena"):
        list(arena.directory_rows(tmp_path))
    [doc] = grades.export_documents([turn()])
    doc["items"][0]["slate_id"] = "elsewhere"
    with pytest.raises(ValueError, match="Contradictory"):
        arena.document_rows(doc)
    changed = turn()
    changed["served_card"]["verdict"] = "b_better"
    changed["graded_at"] = "2001-02-02T16:00:00-08:00"
    with pytest.raises(ValueError, match="same instant"):
        grades.export_documents([turn(), changed])


@pytest.mark.parametrize("envelope", ["shown", "served_card", "served_card_json"])
@pytest.mark.parametrize(
    "surface", [None, "", "discover", "label_triage", "label_private_draft", "absent"]
)
def test_mistagged_duels_never_reach_an_ordinal_reader(tmp_path, envelope, surface):
    row = turn()
    row[envelope] = row.pop("served_card")
    if surface == "absent":
        del row["surface"]
    else:
        row["surface"] = surface
    with pytest.raises(ValueError, match="explicit Arena"):
        grades.export_documents([row])
    with pytest.raises(ValueError, match="explicit Arena"):
        save(tmp_path, {"grades": [row]})
    with closing(sqlite3.connect(tmp_path / "wh")) as db:
        assert db.execute("SELECT COUNT(*) FROM unified_judgments").fetchone() == (0,)


def test_same_instant_utc_and_offset_export_once():
    rows = [turn(i) for i in range(40)]
    other = deepcopy(rows)
    for row in other:
        row["shown"] = row.pop("served_card")
        row["graded_at"] = "2001-02-02T16:00:00-08:00"
    assert grades.export_documents(rows + other) == grades.export_documents(
        other + rows
    )
    assert len(grades.export_documents(rows + other)) == 40


@pytest.mark.parametrize(
    "old,new,changed",
    [
        ({"option_index": 1}, {"option_index": 1, "option_id": "choice"}, True),
        ("choice", {"option_id": "choice"}, True),
        ({"option_id": "choice"}, "choice", True),
        ({"option_index": 1}, {"option_index": 2}, False),
        ("choice", {"option_id": "other"}, False),
        # No ordered offer. An apparent numeric suffix cannot bind an ID to a position.
        ({"option_index": 1}, {"option_id": "opt_1"}, False),
    ],
)
def test_retained_pick_across_request_shapes(tmp_path, old, new, changed):
    first = turn()
    first["served_card"].update(guess_b=old, surprise_b=22)
    second = deepcopy(first)
    second["served_card"].update(guess_b=new, surprise_b=15, revised=True)
    second["graded_at"] = "2001-02-03T00:02:00Z"
    history = save(tmp_path, {"grades": [first, second]})["arena_history"]
    assert history == dict(
        duels=1,
        observed_versions=2,
        changed_basis=int(changed),
        unresolved_pick_mapping=int(
            new in ({"option_id": "opt_1"}, {"option_index": 2})
        ),
    )


@pytest.mark.parametrize(
    "old,new,changed,unknown",
    [
        ((1, "second"), (2, "second"), False, True),
        ((1, "second"), (1, "second"), True, False),
        ((3, "second"), (3, "third"), False, True),
        ((1, "second"), (2, "third"), False, False),
    ],
)
def test_id_moves_or_ambiguous_index_fallback(tmp_path, old, new, changed, unknown):
    rows = []
    for i in range(40):
        for revision, (index, oid) in enumerate((old, new)):
            row = turn(i)
            row["graded_at"] = f"2001-02-03T00:0{revision}:00Z"
            row["served_card"].update(
                guess_b={"option_index": index, "option_id": oid},
                actual_b=55,
                surprise_b=(22, 46)[revision],
                revised=bool(revision),
            )
            rows.append(row)
    for data in (rows, rows[::-1]):
        assert save(tmp_path, {"grades": data})["arena_history"] == dict(
            duels=40,
            observed_versions=80,
            changed_basis=40 * changed,
            unresolved_pick_mapping=40 * unknown,
            **(
                {"unresolved_reference_gap": 40}
                if old[0] != new[0] and old[1] == new[1]
                else {}
            ),
        )


@pytest.mark.parametrize("surface", [arena.SURFACE, "discover", None])
def test_direct_scorecard_refuses_duels_even_after_raw_grade_substitution(
    tmp_path, surface
):
    from tools.ranking import scorecard

    controls = [
        dict(
            slate_id="s",
            expert=False,
            grader="control",
            items=[dict(grade="interesting", item_key="unrelated")],
        )
    ]
    (tmp_path / "control.json").write_text(json.dumps(controls[0]))
    docs = grades.export_documents([turn(i) for i in range(40)])
    for i, doc in enumerate(docs):
        doc["surface"] = surface
        item = doc["items"][0]
        item["grade"] = item["raw_grade"]
        assert grades.validate_grades(doc)
        assert scorecard.grade_problems(doc)
        (tmp_path / f"response-{i}.json").write_text(json.dumps(doc))
        assert not scorecard.load_grades(tmp_path, doc["slate_id"])
    assert scorecard.load_grades(tmp_path, "s") == controls
    assert scorecard.item_gains(docs + controls, expert=False) == {"unrelated": 1}
    assert scorecard.item_gains([dict(d, expert=True) for d in docs], expert=True) == {}


@pytest.mark.asyncio
async def test_both_application_envelopes_replay_one_history(tmp_path):
    from datetime import datetime

    from app.routes.admin_ranking_eval import latest_grades
    from app.utils.all_grades_export import query_all_grades

    # Exercise the actual application serializers with only the SQL results
    # replaced. Both accounts have the same display name.
    rows = []
    for uid in (1, 2):
        for i in range(20):
            saved = turn(i, uid)
            saved["served_card"]["guess_b"] = {"option_id": "opt_1", "option_index": 1}
            saved.update(
                id=len(rows) + 1,
                note=None,
                served_card_json=saved.pop("served_card"),
                graded_at=datetime.fromisoformat(saved["graded_at"]),
            )
            rows.append(SimpleNamespace(**saved))
    latest = latest_grades(rows, include_served_card=True)
    with pytest.raises(ValueError, match="original served turn"):
        grades.export_documents(latest_grades(rows, include_served_card=False))
    assert len(grades.export_documents(latest)) == 40
    results = iter([[(r.id, r.surface, r.graded_at) for r in rows], [], rows, []])

    class Session:
        async def execute(self, statement):
            result = next(results)
            return SimpleNamespace(
                all=lambda: result, scalars=lambda: SimpleNamespace(all=lambda: result)
            )

    mixed = await query_all_grades(Session(), include_shown=True)
    for source in (mixed, {"grades": latest}):
        report = save(tmp_path, source)
        assert report["arena_history"] == dict(
            duels=40, observed_versions=40, changed_basis=0, unresolved_pick_mapping=0
        )
        assert report["total_rows_loaded"] == 0
    with closing(sqlite3.connect(tmp_path / "wh")) as db:
        assert db.execute(
            "SELECT COUNT(DISTINCT grader_key),COUNT(DISTINCT verdict) FROM arena_turns_v1"
        ).fetchone() == (2, 4)


@pytest.mark.parametrize(
    "first_pick,next_pick,gap",
    [
        (1, 2, 43),
        (1, 2, 46),
        (1, 2, 22),
        ({"option_index": 1, "option_id": "third"}, {"option_id": "third"}, 43),
        ({"option_index": 1, "option_id": "third"}, "third", 43),
    ],
)
def test_unbound_choice_is_neither_a_proven_edit_nor_proven_drift(
    tmp_path, first_pick, next_pick, gap
):
    original = turn()
    original["served_card"].update(guess_b=first_pick, surprise_b=22)
    revision = deepcopy(original)
    revision["graded_at"] = "2001-02-03T00:02:00Z"
    revision["served_card"].update(guess_b=next_pick, surprise_b=gap, revised=True)
    other = turn(1)
    other["graded_at"] = "2001-02-03T00:01:00Z"
    for rows in ([original, other, revision], [revision, other, original]):
        assert save(tmp_path, {"grades": rows})["arena_history"] == dict(
            duels=2, observed_versions=3, changed_basis=0, unresolved_pick_mapping=1
        )
    with closing(sqlite3.connect(tmp_path / "wh")) as db:
        assert db.execute("SELECT COUNT(*) FROM unified_judgments").fetchone() == (0,)
        saved = db.execute("SELECT served_json FROM arena_turns_v1").fetchall()
        assert {s for (s,) in saved} == {
            json.dumps(r["served_card"], sort_keys=True) for r in rows
        }


def test_unresolved_reference_does_not_mask_an_observed_change(tmp_path):
    data = []
    for i, (guess, gap) in enumerate(
        [
            ({"option_index": 1, "option_id": "third"}, 22),
            ("third", 43),
            ({"option_id": "third"}, 46),
        ]
    ):
        row = turn()
        row["graded_at"] = f"2001-02-03T00:0{i}:00Z"
        row["served_card"].update(guess_b=guess, surprise_b=gap, revised=bool(i))
        data.append(row)
    assert save(tmp_path, {"grades": data})["arena_history"] == dict(
        duels=1, observed_versions=3, changed_basis=1, unresolved_pick_mapping=1
    )


@pytest.mark.parametrize("first,second", [(1, True), (1, 1.0), (False, 0.0)])
def test_arena_preserves_guess_types_before_collapsing_retries(tmp_path, first, second):
    row = turn()
    row["served_card"]["guess_b"] = {"option_index": first}
    other = deepcopy(row)
    other["served_card"]["guess_b"]["option_index"] = second
    other["graded_at"] = "2001-02-02T16:00:00-08:00"
    for a, b in ((row, other), (other, row)):
        with pytest.raises(ValueError, match="Conflicting Arena responses"):
            grades.export_documents([a, b])
        both = dict(a, shown=b["served_card"])
        with pytest.raises(ValueError, match="original served turn"):
            grades.export_documents([both])
        with pytest.raises(ValueError, match="original served turn"):
            save(tmp_path, {"grades": [both]})
    other["served_card"] = dict(reversed(list(row["served_card"].items())))
    assert grades.export_documents([row, other]) == grades.export_documents([row])


def test_arena_expert_flag_cannot_be_replaced_by_numeric_metadata():
    doc = grades.export_documents([turn()])[0]
    doc["items"][0]["expert"] = 0
    with pytest.raises(ValueError, match="Contradictory Arena document"):
        arena.document_rows(doc)


@pytest.mark.parametrize(
    "old,new", [(False, True), (True, False), (False, 0.0), (1.0, True), (1, False)]
)
def test_noninteger_position_cannot_prove_a_fallback_was_scored(tmp_path, old, new):
    rows = []
    for i, position in enumerate((old, new)):
        gap = 53 if isinstance(position, float) else (0, 36)[int(position)]
        item = turn()
        item["graded_at"] = f"2001-02-03T00:0{i}:00Z"
        item["served_card"].update(
            guess_b={"option_index": position, "option_id": "third"},
            actual_b=63,
            surprise_b=gap,
            revised=bool(i),
        )
        rows.append(item)
    for seq in (rows, rows[::-1]):
        assert save(tmp_path, {"grades": seq})["arena_history"] == dict(
            duels=1, observed_versions=2, changed_basis=0, unresolved_pick_mapping=1
        )
    # A genuine change in later, directly comparable evidence must still count.
    for i, gap in [(2, 53), (3, 49)]:
        item = deepcopy(rows[1])
        item["graded_at"] = f"2001-02-03T00:0{i}:00Z"
        item["served_card"].update(guess_b={"option_id": "third"}, surprise_b=gap)
        rows.append(item)
    assert save(tmp_path, {"grades": rows})["arena_history"] == dict(
        duels=1, observed_versions=4, changed_basis=1, unresolved_pick_mapping=1
    )


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("position", [3, 4, 6, 100, None])
def test_missing_pick_with_an_alternative_resolution(tmp_path, position, reverse):
    # A fixed three-option offer priced 63/27/10. A missed lookup returns
    # the leader percentage, indistinguishable from picking a zero-priced row.
    picks = (
        [
            ({"option_index": position}, 63),
            ({"option_index": position, "option_id": "third"}, 53),
        ]
        if position is not None
        else [({"option_id": "Top choice"}, 63), ("Top choice", 0)]
    )
    rows = []
    for i, (guess, gap) in enumerate(reversed(picks) if reverse else picks):
        item = turn()
        item["graded_at"] = f"2001-02-03T00:0{i}:00Z"
        item["served_card"].update(
            guess_b=guess, actual_b=63, surprise_b=gap, revised=bool(i)
        )
        rows.append(item)
    assert save(tmp_path, {"grades": rows})["arena_history"] == dict(
        duels=1, observed_versions=2, changed_basis=0, unresolved_pick_mapping=1
    )
    for i, gap in [(2, 53), (3, 49)]:
        item = deepcopy(rows[1])
        item["graded_at"] = f"2001-02-03T00:0{i}:00Z"
        item["served_card"].update(guess_b=picks[1][0], surprise_b=gap)
        rows.append(item)
    assert save(tmp_path, {"grades": rows})["arena_history"] == dict(
        duels=1, observed_versions=4, changed_basis=1, unresolved_pick_mapping=1
    )


@pytest.mark.parametrize("changed", [True, False])
def test_ambiguous_fallbacks_do_not_hide_repeated_position_history(tmp_path, changed):
    from itertools import permutations

    rows = []
    for position in (1, 2):
        original = (0, 36, 53)[position]
        updated = (0, 40, 49)[position] if changed else original
        picks = [
            ({"option_index": position, "option_id": label}, original)
            for label in ("second", "third")
        ] + [({"option_index": position}, gap) for gap in (original, updated)]
        for j, order in enumerate(permutations(picks)):
            for t, (guess, gap) in enumerate(order):
                row = turn(j, uid=position)
                row["graded_at"] = f"2001-02-03T00:0{t}:00Z"
                row["served_card"].update(
                    guess_b=guess, actual_b=63, surprise_b=gap, revised=bool(t)
                )
                rows.append(row)

    for data in (rows, rows[::-1]):
        assert save(tmp_path, {"grades": data})["arena_history"] == dict(
            duels=48,
            observed_versions=192,
            changed_basis=48 * changed,
            unresolved_pick_mapping=48,
        )
