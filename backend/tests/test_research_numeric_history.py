"""Numeric exposure replay with synthetic history and no product access."""

import json
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.research_loop import exposure, reconcile
from tools.research_loop.schema import init_warehouse
from tools.research_loop.single_engine import load_training_dataset


@pytest.fixture
def db(tmp_path):
    with closing(init_warehouse(tmp_path / "wh")) as conn:
        conn.execute(
            "INSERT INTO catalog_snapshots VALUES('s','2000-01-01T00:00:00Z','test',60,0,NULL)"
        )
        conn.commit()
        yield conn


def add(db, mid, *, ref=None, held=False):
    ref = ref or f"unit-{mid}"
    db.execute(
        """INSERT INTO market_atoms(atom_id,market_id,snapshot_id,source,external_id,
            atom_kind,raw_title,canonical_proposition,book_valid,taste_valid,
            twin_equivalence_id,entailment_group_id,story_cluster_id,cv_fold,is_sealed_eval)
           VALUES(?,?,'s','fixture',?,'binary_market',?,?,1,1,?,?,?,0,?)""",
        (ref, mid, ref, ref, ref, ref, ref, ref, held),
    )
    db.commit()


def record(item, pos, source):
    when = "2000-01-02T00:00:00Z"
    row = {
        "grader": "a" if pos % 2 else "b",
        "expert": True,
        "item_key": item,
        "position": pos,
        "served_card": {
            "kind": "keep_fix_drop",
            "item_key": item,
            "position": pos,
            "card": {"title": "unit-" + item.split(":")[-1]},
        },
    }
    if source == "ranking_grades":
        row.update(
            surface="label_triage", slate_id="test", grade="keep", graded_at=when
        )
    else:
        row.update(set="test", answer="keep", time=when)
    return row


def ingest(tmp_path, rows, source="ranking_grades"):
    file = tmp_path / "export.json"
    field = "grades" if source == "ranking_grades" else "rows"
    file.write_text(
        json.dumps(
            {
                field: rows,
                "total": len(rows),
                "count": len(rows),
                "offset": 0,
                "limit": len(rows),
                "has_more": False,
            }
        )
    )
    reconcile.reconcile_all_grades(
        tmp_path / "wh",
        tmp_path / "empty",
        sources_config={source: file},
        founder_id="a",
    )


SHAPES = [
    ("futures:", 1),
    ("market:", 1),
    ("bundle:fixture:", 2),
    ("bundle:fixture:tag:", 3),
]


@pytest.mark.parametrize("source", ["ranking_grades", "answers_export"])
@pytest.mark.parametrize(
    "prefix,width,mask", [(p, n, m) for p, n in SHAPES for m in range(2**n)]
)
def test_each_partial_catalog_and_reimport(db, tmp_path, source, prefix, width, mask):
    expected = {"a": set(), "b": set()}
    rows = []
    missing = []
    for i in range(20):
        ids = list(range(1 + width * i, 1 + width * (i + 1)))
        for j, mid in enumerate(ids):
            if (1 << j) & mask:
                add(db, mid)
            else:
                missing.append(mid)
        if i % 4 >= 2:
            ids.reverse()
        row = record(prefix + "-".join(map(str, ids)), i + 1, source)
        rows.append(row)
        expected[row["grader"]].update(f"unit-{mid}" for mid in ids)
    add(db, 999)
    ingest(tmp_path, rows, source)
    original = list(db.execute("SELECT * FROM unified_judgments ORDER BY judgment_uid"))
    assert len(original) == len(rows)

    def check():
        carried = exposure.snapshot_exposures(db)
        for grader, stories in expected.items():
            present = stories - {f"unit-{mid}" for mid in missing}
            assert exposure.offer_components(db, grader)[0] == present
            assert {
                story
                for g, story in carried
                if g == exposure._grader_key(grader) and story.startswith("unit-")
            } == present
        # Only originally bound, fully verified singles can train. No later upgrade.
        dataset = load_training_dataset(db, grader_id="a")
        assert len(dataset["items"]) == (10 if width == 1 and mask else 0)
        assert not dataset["pairs"]

    check()
    for mid in missing:
        add(db, mid)
    missing.clear()
    check()
    for _ in range(2):
        ingest(tmp_path, rows, source)
        assert (
            list(db.execute("SELECT * FROM unified_judgments ORDER BY judgment_uid"))
            == original
        )
        check()


@pytest.mark.parametrize(
    "stored", ["[1]", "[1,3]", "[1,2,2]", "[true,2]", "null", None]
)
def test_conflict_blocks_blind_use_without_crossing_audiences(db, tmp_path, stored):
    ingest(tmp_path, [record("bundle:fixture:1-2", 1, "ranking_grades")])
    with db:
        db.execute("UPDATE unified_judgments SET market_ids_json=?", (stored,))
    add(db, 1)
    assert not exposure.offer_components(db, "b")[0]
    with pytest.raises(ValueError, match="uncertain numeric"):
        exposure.offer_components(db, "a")
    with pytest.raises(ValueError, match="uncertain numeric"):
        exposure.snapshot_exposures(db)


def test_ambiguous_catalog_keeps_all_possible_matches_out(db, tmp_path):
    ingest(tmp_path, [record("market:1", 1, "ranking_grades")])
    add(db, 1)
    add(db, 1, ref="duplicate")
    add(db, 2, ref="alias")
    add(db, 3, ref="held", held=True)
    with db:
        db.execute(
            "UPDATE market_atoms SET twin_equivalence_id='shared' WHERE market_id IN (1,2)"
        )
    assert exposure.offer_components(db, "a")[0] == {
        "unit-1",
        "duplicate",
        "alias",
        "held",
    }
    assert exposure.offer_components(db, "b")[0] == {"held"}
    assert not load_training_dataset(db, grader_id="a")["items"]


def test_conflicting_audience_blocks_both_without_conferring_a_grade(db, tmp_path):
    row = record("futures:7", 1, "ranking_grades")
    ingest(tmp_path, [dict(row, grader_id="b")])
    add(db, 7)
    for grader in ("a", "b", None):
        assert exposure.offer_components(db, grader)[0] == {"unit-7"}
    assert not load_training_dataset(db)["items"]


@pytest.mark.parametrize("source", ["ranking_grades", "answers_export"])
def test_numeric_history_crosses_catalogs_before_members_arrive(
    tmp_path, monkeypatch, source
):
    from tests.test_research_cli import _grow_catalog
    from tests.test_research_loop import (
        _FIXTURE_AS_OF,
        _build_fixture_catalog,
        catalog_time,
    )
    from tools.research_loop import atomize

    monkeypatch.setattr(atomize, "datetime", catalog_time())
    previous = None
    for i in range(4):
        catalog = _build_fixture_catalog(tmp_path / f"input{i}")
        wh = tmp_path / ("wh" if not i else f"next{i}")
        if i >= 2:
            _grow_catalog(catalog, "late", 32 if i == 2 else 64)
        atomize.atomize_catalog(
            catalog, wh, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=previous
        )
        if not i:
            rows = [
                record(f"bundle:fixture:{mid}-{mid + 32}", mid - 99, source)
                for mid in range(100, 132)
            ]
            ingest(tmp_path, rows, source)
        with closing(init_warehouse(wh)) as conn:
            bindings = exposure.snapshot_exposures(conn)
            assert sum(token.startswith("fun:") for _, token in bindings) == 64
            if i:
                assert not conn.execute("SELECT 1 FROM unified_judgments").fetchone()
            if i >= 2:
                stories = dict(
                    conn.execute(
                        "SELECT market_id,story_cluster_id FROM market_atoms WHERE market_id>=100 AND is_sealed_eval=0"
                    )
                )
                unrelated, components = exposure.offer_components(conn, "other")
                assert len(stories) >= 16
                assert not unrelated.intersection(stories.values())
                for parity, grader in enumerate(("a", "b")):
                    seen, _ = exposure.offer_components(conn, grader)
                    groups = {
                        components[s] for mid, s in stories.items() if mid % 2 == parity
                    }
                    expected = {s for s, group in components.items() if group in groups}
                    assert seen == unrelated | expected
        previous = wh


def test_reversing_stored_ids_never_changes_bundle_exclusions(db, tmp_path):
    ingest(tmp_path, [record("bundle:fixture:8-9", 1, "ranking_grades")])
    with db:
        db.execute("UPDATE unified_judgments SET market_ids_json='[9,8]'")
    add(db, 9)
    assert exposure.offer_components(db, "a")[0] == {"unit-9"}
    add(db, 8)
    assert exposure.offer_components(db, "a")[0] == {"unit-8", "unit-9"}
    assert not exposure.offer_components(db, "b")[0]


def test_unrelated_opaque_keys_and_other_members_are_untouched(db, tmp_path):
    ingest(tmp_path, [record("fun:fixture:absent", 1, "ranking_grades")])
    add(db, 4)
    assert not exposure.offer_components(db, "a")[0]
    assert not exposure.snapshot_exposures(db)
