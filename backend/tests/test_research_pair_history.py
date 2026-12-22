"""Synthetic Fun pairing imports. No inbox, grades, or roster required."""

import json
import sys
from contextlib import closing
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.utils import fun_label_batch as fun

from tools.research_loop import exposure, pair_history, reconcile, single_engine
from tools.research_loop.schema import init_warehouse


def add(c, i, *, venue=None, mid=None, sealed=False):
    ref = f"unit-{i}"
    c.execute(
        """INSERT INTO market_atoms(
           atom_id,market_id,snapshot_id,source,external_id,atom_kind,raw_title,
           canonical_proposition,book_valid,taste_valid,twin_equivalence_id,
           entailment_group_id,story_cluster_id,cv_fold,is_sealed_eval)
           VALUES(?,?,'s','unit',?,'binary_market',?,?,1,1,?,?,?,0,?)""",
        (ref, mid or i, venue or ref, ref, ref, ref, ref, ref, sealed),
    )
    c.commit()


@pytest.fixture()
def db(tmp_path, monkeypatch):
    roster = tmp_path / "roster"
    pairs = [
        ["fixture", ["unit", f"unit-{i}"], ["unit", f"unit-{i + 1}"]]
        for i in range(1, 41, 2)
    ]
    roster.write_text(json.dumps({"pairs": pairs}))
    monkeypatch.setattr(pair_history, "MANIFEST", roster)
    with closing(init_warehouse(tmp_path / "wh")) as c:
        c.execute(
            "INSERT INTO catalog_snapshots VALUES('s','2000-01-01T00:00:00Z','test',40,0,NULL)"
        )
        c.commit()
        yield c


def key(kind="manifest", reserved=False):
    for i in range(1, 41, 2):
        item = (
            fun.fun_item_key(("unit", f"unit-{i + 1}"), ("unit", f"unit-{i}"))
            if kind == "manifest"
            else f"{kind}:{i + 1}:{i}"
        )
        if fun.fun_reserved(fun.FUN_PAIRS, item) == reserved:
            return item, i
    raise AssertionError("fixture missing requested split")


def load(tmp_path, item, source="answers_export", **details):
    row = {"grader": "fixture", "item_key": item}
    if source == "answers_export":
        row.update(set=fun.FUN_PAIRS, answer="keep", raw_grade="shareable")
    else:
        row.update(
            slate_id=fun.FUN_PAIRS, surface="label_triage", grade="great", expert=True
        )
    row.update(details)
    path = tmp_path / "fixture"
    path.write_text(
        json.dumps({"rows" if source == "answers_export" else "grades": [row]})
    )
    reconcile.reconcile_all_grades(
        tmp_path / "wh",
        tmp_path / "empty",
        sources_config={source: path},
        founder_id="fixture",
    )


@pytest.mark.parametrize("kind", ["manifest", "pair", "fun"])
@pytest.mark.parametrize("source", ["answers_export", "ranking_grades"])
def test_two_members_one_whole_no_single_or_other_audience(tmp_path, db, kind, source):
    item, i = key(kind)
    add(db, i)
    add(db, i + 1)
    load(tmp_path, item, source)
    load(tmp_path, item, source)
    (row,) = db.execute("SELECT * FROM unified_judgments")
    expert = source == "ranking_grades"
    assert row["target_kind"] == "combination" and row["judgment_type"] == "ordinal_5"
    assert row["canonical_grade"] == ("great" if expert else "keep")
    assert row["is_founder"] == int(expert)
    assert json.loads(row["market_ids_json"]) == [i, i + 1]
    identities = {f"unit-{i}", f"unit-{i + 1}"}
    assert set(json.loads(row["atom_ids_json"])) == identities
    assert row["right_atom_ids_json"] is None and row["cv_fold"] is None
    assert exposure.offer_components(db, "fixture")[0] == identities
    assert not exposure.offer_components(db, "other")[0]
    assert not single_engine.load_training_dataset(db)["items"]
    # Simulate an old, wrongly classified import. The old vote stays untouched.
    with db:
        db.execute("DELETE FROM comparison_keys")
        db.execute(
            "UPDATE unified_judgments SET target_kind='single_atom', atom_ids_json='[]'"
        )
    assert exposure.offer_components(db, "fixture")[0] == identities
    assert len(exposure.snapshot_exposures(db)) == 4
    assert not single_engine.load_training_dataset(db)["items"]
    before = list(db.execute("SELECT * FROM unified_judgments"))
    load(tmp_path, item, source)
    assert list(db.execute("SELECT * FROM unified_judgments")) == before
    assert exposure.offer_components(db, "fixture")[0] == identities
    assert not exposure.offer_components(db, "other")[0]


@pytest.mark.parametrize("kind", ["manifest", "pair", "fun"])
@pytest.mark.parametrize(
    "problem", ["reserved", "sealed", "missing", "venue", "market"]
)
@pytest.mark.parametrize("source", ["ranking_grades", "answers_export"])
def test_unsafe_answer_only_carries_both_exposures(tmp_path, db, kind, problem, source):
    item, i = key(kind, problem == "reserved")
    add(db, i)
    if problem != "missing":
        add(db, i + 1, sealed=problem == "sealed")
    if problem == "venue":
        add(db, 100, venue=f"unit-{i}")
    if problem == "market":
        add(db, 100, mid=i + 1)
    # No answer can be decoded. The two structural references are enough.
    load(tmp_path, item, source, answer=None, raw_grade=None, grade=None)
    assert db.execute("SELECT count(*) FROM unified_judgments").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM comparison_keys").fetchone()[0] == 2
    if problem == "missing":
        assert len(exposure.snapshot_exposures(db)) == 3
        add(db, i + 1)
    assert {f"unit-{i}", f"unit-{i + 1}"} <= exposure.offer_components(db, "fixture")[0]


@pytest.mark.parametrize("bad", ["fun-unknown", "fun:0:1", "pair:2:2", "pair:-1:3"])
def test_no_title_fallback_on_unbound_pair(db, tmp_path, bad):
    with pytest.raises(ValueError, match="unknown Fun pair identity"):
        load(tmp_path, bad)


def test_wrong_surface_and_grade_cannot_recode_pair(db, tmp_path):
    item, i = key()
    add(db, i)
    add(db, i + 1)
    with pytest.raises(ValueError, match="conflicting Fun pair"):
        load(tmp_path, item, surface="label_fun_choice")
    with pytest.raises(ValueError, match="disagree"):
        load(tmp_path, item, raw_grade="neither")
    load(tmp_path, item, answer="drop", raw_grade="neither", grader="unknown")
    assert (
        db.execute("SELECT canonical_grade FROM unified_judgments").fetchone()[0]
        == "drop"
    )
    assert len(exposure.offer_components(db, "other")[0]) == 2
