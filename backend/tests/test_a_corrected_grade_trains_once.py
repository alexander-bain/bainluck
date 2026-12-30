"""A card corrected with Back trains once, with its newest grade (#16314).

In an ordinary set, Back stores a change as a second save of the same card. The offline
trainer saw two different grades and set the card aside. Two people can still disagree,
and so can one person in two sets. Every name and market here is invented.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from itertools import permutations
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, update

from app.main import app
from app.models.models import RankingGrade
from app.utils import fun_label_batch as fun
from app.utils.unified_labeling import decode_label_grade
from tests.test_fun_flag_revision_after_second_look_16314 import _seed_fun_fixture
from tests.test_research_grade_checks import _row, atoms  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from tools.research_loop import grade_checks  # noqa: E402
from tools.research_loop import train_live_taste_model as taste  # noqa: E402
from tools.research_loop.reconcile import reconcile_all_grades  # noqa: E402
from tools.research_loop.schema import init_warehouse  # noqa: E402
from tools.research_loop.single_engine import load_training_dataset  # noqa: E402

RAW = {"keep": "shareable", "fix": "interesting", "drop": "neither"}
TARGET = {"great": 2, "keep": 1, "dull": 0}
A, B = "fixture-a", "fixture-b"


def save(grade: str, minute: int, person: str = A, card_set: str = "test", **changes):
    """One saved grade of the one invented card."""
    return _row(
        judgment_uid=f"{person} {card_set} {minute} {grade}",
        grader_id=person,
        slate_id=card_set,
        raw_grade=RAW.get(grade, grade),
        canonical_grade=grade,
        ordinal_target=TARGET.get(grade),
        graded_at=f"2026-06-16T10:{minute:02}:00Z",
        **changes,
    )


def trained(rows, atoms, person=A):  # noqa: F811
    """What counts and why the rest does not. The order of the rows never matters."""
    results = []
    for order in permutations(rows):
        why: Counter[str] = Counter()
        kept = grade_checks.eligible_judgments(
            order, atoms, grader_id=person, rejection_counts=why
        )
        results.append(([row["canonical_grade"] for row, _, _ in kept], dict(why)))
    assert all(result == results[0] for result in results), results
    return results[0]


def test_one_grade_counts_once(atoms):  # noqa: F811
    assert trained([save("keep", 0)], atoms) == (["keep"], {})
    again = [save("keep", 0), save("keep", 1)]
    assert trained(again, atoms) == (["keep"], {"duplicate": 1})
    assert grade_checks.eligible_judgments(reversed(again), atoms) == [again[0]]


def test_a_retry_after_a_correction_still_uses_the_last_save(atoms):  # noqa: F811
    grades = ("keep", "dull", "keep", "keep")
    rows = [save(grade, minute) for minute, grade in enumerate(grades)]
    retry = rows[-1]
    assert trained(rows, atoms) == (["keep"], {"replaced": 2, "duplicate": 1})
    assert grade_checks.eligible_judgments(rows, atoms) == [retry]
    retry[0]["graded_at"] = atoms["one"].resolution_date
    assert trained(rows, atoms) == (
        [],
        {"replaced": 2, "duplicate": 1, "already_resolved": 1},
    )


@pytest.mark.parametrize(
    "grades, why",
    [
        (("keep", "dull"), {"replaced": 1}),
        (("dull", "great"), {"replaced": 1}),
        (("great", "fix"), {"replaced": 1}),
        (("keep", "dull", "great"), {"replaced": 2}),
        (("keep", "dull", "keep"), {"replaced": 2}),
    ],
)
def test_a_grade_changed_with_back_counts_once_with_the_newest(
    atoms,  # noqa: F811
    grades,
    why,
):
    rows = [save(grade, minute) for minute, grade in enumerate(grades)]
    assert trained(rows, atoms) == ([grades[-1]], why)


def test_the_newest_grade_goes_by_the_instant_not_by_the_text(atoms):  # noqa: F811
    late = save("dull", 0)
    late[0]["graded_at"] = "2026-06-16T05:30:00-07:00"
    assert trained([save("keep", 45), late], atoms) == (["dull"], {"replaced": 1})


def test_two_graders_each_keep_their_own_grade(atoms):  # noqa: F811
    changed = [save("keep", 0), save("dull", 2)]
    other = [save("great", 1, B), save("great", 5, B)]
    rows = changed + other
    assert trained(rows, atoms) == (["dull"], {"replaced": 1, "other_grader": 2})
    assert trained(rows, atoms, B) == (["great"], {"duplicate": 1, "other_grader": 2})
    with pytest.raises(ValueError, match="grader_id"):
        grade_checks.eligible_judgments(rows, atoms)


def test_one_person_can_still_disagree_between_two_sets(atoms):  # noqa: F811
    first, second = save("keep", 0), save("dull", 5, card_set="another set")
    assert trained([first, second], atoms) == ([], {"conflict": 2})
    changed = save("dull", 1)
    agree = trained([first, changed, second], atoms)
    assert agree == (["dull"], {"replaced": 1, "duplicate": 1})
    second = save("keep", 5, card_set="another set")
    apart = trained([first, changed, second], atoms)
    assert apart == ([], {"replaced": 1, "conflict": 2})


def test_two_grades_at_one_instant_are_still_set_aside(atoms):  # noqa: F811
    rows = [save("keep", 3), save("dull", 3)]
    assert trained(rows, atoms) == ([], {"conflict": 2})
    rows.append(save("great", 1))
    assert trained(rows, atoms) == ([], {"conflict": 3})


@pytest.mark.parametrize(
    "problem, reason",
    [
        ({"shown_text_json": None}, "missing_frozen_wording"),
        ({"graded_at": "2026-06-21T00:00:00Z"}, "already_resolved"),
    ],
)
def test_a_replaced_grade_never_comes_back(atoms, problem, reason):  # noqa: F811
    newest = save("dull", 1)
    newest[0].update(problem)
    rows = [save("keep", 0), newest]
    assert trained(rows, atoms) == ([], {"replaced": 1, reason: 1})


def test_a_comparison_with_two_answers_is_still_set_aside(atoms):  # noqa: F811
    left = _row(pair=True, graded_at="2026-06-16T10:00:00Z")
    right = _row(
        pair=True,
        judgment_uid="v",
        graded_at="2026-06-16T10:01:00Z",
        raw_grade="interesting",
        canonical_grade="right",
    )
    assert trained([left, right], atoms) == ([], {"conflict": 2})


def test_a_locked_evaluation_answer_is_left_alone(atoms):  # noqa: F811
    """A finished batch trains on the answers it was scored on, whatever came later."""
    batch = {
        "source_file": "prospective",
        "retrospective_cv_only": 0,
        "population_regime": "prospective_v1_1",
        "surface": "label_private_draft",
        "item_key": "one",
        "shown_text_json": '{"prompt":"Fixture one"}',
    }
    locked, later = save("keep", 0, **batch), save("dull", 5, **batch)
    kept = grade_checks.eligible_refit_judgments(
        [locked, later], atoms, grader_id=A, assigned_uids={locked[0]["judgment_uid"]}
    )
    assert kept == [locked]


def exported(db) -> list[dict]:
    """Every saved row of the set, as a full export of the grades holds it."""
    rows = db.execute(
        select(RankingGrade).where(RankingGrade.slate_id == fun.FUN_SINGLES)
    )
    return [
        {
            "surface": r.surface,
            "slate_id": r.slate_id,
            "item_key": r.item_key,
            "position": r.position,
            "grader_id": r.grader,
            "expert": bool(r.expert),
            "is_founder": True,
            "raw_grade": r.grade,
            "grade": decode_label_grade(r.surface, r.grade),
            "graded_at": r.graded_at.replace(tzinfo=UTC).isoformat(),
            "served_card_json": r.served_card_json,
        }
        for r in rows.scalars()
    ]


def catalog(
    path: Path,
    keys: list[str],
    titles: dict[str, str],
    *,
    settles: datetime | None = None,
) -> None:
    conn = init_warehouse(path)
    snapshot = (settles or datetime.now(UTC)) - timedelta(days=1)
    with conn:
        conn.execute(
            "INSERT INTO catalog_snapshots VALUES(?,?,?,?,?,?)",
            ("snapshot", snapshot.isoformat(), "made up", len(keys), 0, None),
        )
        for i, key in enumerate(keys):
            _, source, external_id = key.split(":", 2)
            conn.execute(
                """INSERT INTO market_atoms(
                    atom_id, market_id, snapshot_id, source, external_id, atom_kind,
                    raw_title, canonical_proposition, resolution_date, book_valid, taste_valid,
                    twin_equivalence_id, entailment_group_id, story_cluster_id, cv_fold
                ) VALUES(?,?,'snapshot',?,?,'binary_market',?,?,?,1,1,?,?,?,?)""",
                (key, i + 1, source, external_id, titles[key], titles[key])
                + (settles.isoformat() if settles else None, key, key, f"story {i}", i),
            )
    conn.close()


@pytest.mark.parametrize("first, second", [("keep", "dull"), ("dull", "keep")])
@pytest.mark.parametrize("exports", [(3,), (2, 3), (3, 2)])
@pytest.mark.parametrize(
    "last_minute", [-2, 1], ids=["before_settlement", "after_settlement"]
)
def test_second_correction_uses_the_final_save_or_nothing(
    tmp_path, first, second, exports, last_minute
):
    """A return to the first choice is a new decision, even across overlapping exports."""
    key, title = "fun:fixture:one", "Fixture one"
    warehouse = tmp_path / "offline.sqlite"
    settles = datetime(2026, 6, 20, 15, tzinfo=UTC)
    catalog(warehouse, [key], {key: title}, settles=settles)
    rows = [
        {
            "surface": "label_triage",
            "slate_id": "test",
            "item_key": key,
            "position": 1,
            "grader_id": A,
            "is_founder": True,
            "raw_grade": RAW.get(grade, grade),
            "grade": grade,
            "graded_at": (settles + timedelta(minutes=minute)).isoformat(),
            "served_card_json": {
                "kind": "keep_fix_drop",
                "item_key": key,
                "position": 1,
                "card": {"title": title},
            },
        }
        for minute, grade in [(-4, first), (-3, second), (last_minute, first)]
    ]
    for count in exports:
        source = tmp_path / f"export-{count}.json"
        source.write_text(json.dumps({"count": count, "grades": rows[:count]}))
        reconcile_all_grades(
            warehouse,
            tmp_path / "no catalog.sqlite",
            sources_config={"ranking_grades": source},
            founder_id=A,
        )

    with closing(sqlite3.connect(warehouse)) as conn:
        training = load_training_dataset(conn, grader_id=A)
        examples = taste.load_founder_single_examples(warehouse, grader_id=A)
        history = conn.execute(
            "SELECT graded_at, canonical_grade, judgment_uid FROM unified_judgments"
        ).fetchall()
    assert {(at, grade) for at, grade, _ in history} == {
        (row["graded_at"], row["grade"]) for row in rows
    }
    (latest_uid,) = [uid for at, _, uid in history if at == rows[-1]["graded_at"]]
    expected = [latest_uid] if last_minute < 0 else []
    assert [item.judgment_uid for item in training["items"]] == expected
    assert [row["judgment_uid"] for row in examples] == expected
    assert training["stats"]["rejections"].get("already_resolved", 0) == int(
        last_minute >= 0
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("newer_export_first", [False, True])
async def test_what_back_saves_on_the_server_is_what_the_trainer_counts(
    tmp_path, monkeypatch, newer_export_first
):
    db, singles, _ = _seed_fun_fixture(tmp_path, monkeypatch, count=20)
    everything = [fun.fun_item_key(tuple(single)) for single in singles]
    keys = [k for k in everything if not fun.fun_reserved(fun.FUN_SINGLES, k)][:3]
    root = "/api/admin/ranking/label"
    owner = {"Authorization": "Bearer o"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        deck = await client.get(f"{root}/batch/{fun.FUN_SINGLES}", headers=owner)
        position = {i["item_key"]: i["position"] for i in deck.json()["items"]}

        async def grade(key: str, answer: str, **more) -> None:
            body = {"batch_id": fun.FUN_SINGLES, "item_key": key, "answer": answer}
            body.update(position=position[key], **more)
            res = await client.post(f"{root}/answers", headers=owner, json=body)
            assert res.status_code == 200, res.text

        for key in keys:
            await grade(key, "keep")
        # The test database keeps whole seconds, and a person takes longer than that.
        a_minute_ago = datetime.now(UTC) - timedelta(minutes=1)
        db.execute(update(RankingGrade).values(graded_at=a_minute_ago))
        db.commit()
        before = exported(db)
        await grade(keys[1], "dull", revise=True)
        after = exported(db)
    assert (len(before), len(after)) == (3, 4)

    warehouse = tmp_path / "offline.sqlite"
    catalog(
        warehouse,
        keys,
        {row["item_key"]: row["served_card_json"]["card"]["title"] for row in before},
    )
    person = before[0]["grader_id"]
    exports = [("before.json", before), ("after.json", after)]
    for name, rows in reversed(exports) if newer_export_first else exports:
        source = tmp_path / name
        source.write_text(json.dumps({"count": len(rows), "grades": rows}))
        reconcile_all_grades(
            warehouse,
            tmp_path / "no catalog.sqlite",
            sources_config={"ranking_grades": source},
            founder_id=person,
        )

    expected = {keys[0]: "keep", keys[1]: "dull", keys[2]: "keep"}
    conn = sqlite3.connect(warehouse)
    training = load_training_dataset(conn, grader_id=person)
    conn.close()
    assert len(training["items"]) == 3
    assert {i.item_key: i.canonical_grade for i in training["items"]} == expected
    assert "conflict" not in training["stats"]["rejections"]
    examples = taste.load_founder_single_examples(warehouse, grader_id=person)
    assert len(examples) == 3
    assert {row["item_key"]: row["canonical_grade"] for row in examples} == expected
