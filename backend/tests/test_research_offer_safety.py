"""Regression cases for membership, tied search results and matched controls."""

from __future__ import annotations

import json
import random
import sqlite3
import string
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_research_grade_checks import _comparison

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import atomize, retrieval_audit, stage_batches
from tools.research_loop.exposure import offer_components
from tools.research_loop.gemini_adapter import pack_embedding_f32
from tools.research_loop.reconcile import reconcile_all_grades
from tools.research_loop.schema import init_warehouse
from tools.research_loop.single_engine import MarketItem
from tools.research_loop.split_guard import excluded_stories, subject_keys


@pytest.mark.parametrize(
    "prefix", ["Will", "Does", "Can", "Will the", "Will The", "Could", ""]
)
def test_alias_across_generated_and_semantic_fields(prefix):
    rng = random.Random(48706)
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE market_atoms(atom_id,story_cluster_id,is_sealed_eval,alias_subject_id)"
    )
    conn.execute("CREATE TABLE atom_semantics(atom_id,primary_entity)")
    for idx in range(256):
        name = " ".join(
            "".join(rng.choices(string.ascii_lowercase, k=8)).title()
            for _ in range(2 + idx % 2)
        )
        alias = atomize._make_alias_subject_id(f"{prefix} {name} open a workshop?")
        assert name.lower().replace(" ", "") in subject_keys(alias)
        a, b = f"first-{idx}", f"second-{idx}"
        conn.executemany(
            "INSERT INTO market_atoms VALUES(?,?,?,?)",
            [(a, a, 1, alias), (b, b, 0, None)],
        )
        conn.execute("INSERT INTO atom_semantics VALUES(?,?)", (b, name.lower()))
    assert len(excluded_stories(conn)) == 512
    assert subject_keys("ent_will_stone") == {"willstone"}
    conn.close()


def test_event_copies_follow_twin_equivalence():
    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE market_atoms(story_cluster_id,is_sealed_eval,
        event_linked,canonical_proposition,taste_valid,book_valid,twin_equivalence_id)""")
    original = "Will the observatory reopen?"
    for i, title in enumerate(
        [
            original,
            original.lower(),
            original[:-1],
            original.replace(" ", "  "),
            original[:-1] + "？",
            "Separate?",
        ]
    ):
        conn.execute(
            "INSERT INTO market_atoms VALUES(?,0,?,?,1,1,?)",
            (str(i), int(i == 0), title, atomize._make_twin_equivalence_id(title)),
        )
    assert excluded_stories(conn) == {"0", "1", "2", "3", "4"}
    conn.close()


@pytest.mark.parametrize("partner", ["held", "missing"])
@pytest.mark.parametrize("reverse", [False, True])
def test_exposure_independent_of_pair_admission(tmp_path, partner, reverse):
    db = tmp_path / "catalog.sqlite"
    conn = init_warehouse(db)
    with conn:
        conn.execute(
            "INSERT INTO catalog_snapshots VALUES('s','2026-06-15T00:00:00Z','fixture',51,0,NULL)"
        )
        for i in range(51):
            key = f"v{i}" if i < 50 else "held"
            conn.execute(
                """INSERT INTO market_atoms(atom_id,market_id,snapshot_id,source,external_id,
                atom_kind,raw_title,canonical_proposition,book_valid,taste_valid,twin_equivalence_id,entailment_group_id,story_cluster_id,cv_fold,is_sealed_eval)
                VALUES(?,?,'s','fixture',?,'binary_market',?,?,1,1,?,?,?,?,?)""",
                (
                    key,
                    i,
                    key,
                    key,
                    key,
                    key,
                    key,
                    key,
                    0 if i < 50 else None,
                    int(i == 50),
                ),
            )
    rows = []
    for i in range(50):
        saved = _comparison()
        saved["item_key"] = saved["shown"]["item_key"] = f"choice-{i}"
        a, b = f"fun:fixture:v{i}", f"fun:fixture:{partner}"
        if reverse:
            a, b = b, a
        saved["shown"]["comparison"].update(left_keys=[a], right_keys=[b])
        rows.append(saved)
    file = tmp_path / "input.json"
    file.write_text(
        json.dumps(
            {
                "grades": rows,
                "count": 50,
                "total": 50,
                "offset": 0,
                "limit": 50,
                "has_more": False,
            }
        )
    )
    reconcile_all_grades(
        db,
        tmp_path / "empty.sqlite",
        sources_config={"comparisons_861": file},
        founder_id="fixture-a",
    )
    assert {r[1] for r in conn.execute("PRAGMA table_info(comparison_exposure)")} == {
        "grader_id",
        "atom_id",
    }
    assert not load_pairs(conn)
    for legacy in (False, True):
        if legacy:
            conn.execute("DROP TABLE comparison_exposure")
        assert len(offer_components(conn, "fixture-a")[0]) == 51
        assert offer_components(conn, "fixture-b")[0] == {"held"}
    conn.close()


def load_pairs(conn):
    from tools.research_loop.single_engine import load_training_dataset

    return load_training_dataset(conn)["pairs"]


@pytest.mark.parametrize("flat", [False, True])
def test_family_tie_expectations_are_id_and_anchor_independent(flat, monkeypatch):
    pytest.importorskip("scipy")
    rows = []
    for i in range(20):
        title = f"Q{i}"
        rows.append(
            MarketItem(
                atom_id=str(i),
                story_cluster_id=f"story-{i}",
                raw_title=title,
                canonical_proposition=title,
                cv_fold=i % 5,
                parent_group_id=f"family-{i // 2}",
                model_version="embedding-only:embedding001-v1",
                embedding_f32=pack_embedding_f32(
                    [float(j == (0 if flat else i)) for j in range(768)]
                ),
            )
        )
    monkeypatch.setattr(retrieval_audit, "fetch_catalog_atoms", lambda _: rows)
    for seed in range(40):
        for i, row in enumerate(rows):
            row.atom_id = f"unit-{seed:04}-{i:04}"
        for alternate in (False, True):
            result = retrieval_audit.family_retrieval(None, alternate=alternate)
            assert result["boundary_ties"] == 10
            for arm in result["arms"].values():
                assert arm["hits"] == pytest.approx(50 / 19)
                assert arm["first"] == pytest.approx(10 / 19)
                assert arm["mrr"] == pytest.approx(
                    sum(1 / i for i in range(1, 20)) / 19
                )


def test_match_can_move_an_earlier_control():
    for seed in range(200):
        ids = [f"n{seed}-{i}" for i in range(8)]
        inputs = [
            {"atom_id": a, "p_market": p, "volume_24h": 8, "story_cluster_id": a}
            for a, p in zip(
                ids, (0.36, 0.38, 0.44, 0.46, 0.40, 0.42, 0.32, 0.34), strict=True
            )
        ]
        candidates = [
            SimpleNamespace(
                combo_id=ids[i],
                atom_ids=ids[i : i + 2],
                score=1.0,
                generator="G2_same" if i < 4 else "matched_random_control",
            )
            for i in range(0, 8, 2)
        ]
        for order in (candidates, candidates[::-1]):
            result = stage_batches._select_batch_2_combos(
                order, [], inputs, random.Random(472), require_verified=True
            )
            links = {
                c["candidate"].combo_id: c["match"]["anchor"]
                for c in result
                if c["match"]
            }
            assert links == {ids[4]: ids[2], ids[6]: ids[0]}


def test_generated_aliases_force_regrouping_of_crossed_folds():
    from tools.research_loop.eval_harness import _build_leak_free_folds

    items = [
        MarketItem(
            atom_id=str(i),
            story_cluster_id=f"story-{i}",
            raw_title=f"Fictional workshop {i}",
            canonical_proposition=f"Fictional workshop {i}",
            alias_subject_id=f"ent_can_artisan_{i // 2}" if i % 2 else None,
            primary_entity=f"Artisan {i // 2}" if not i % 2 else None,
            cv_fold=i % 5,
        )
        for i in range(374)
    ]
    folds, _ = _build_leak_free_folds(items)
    assert len(set(folds)) == 5
    assert folds[::2] == folds[1::2]


@pytest.mark.parametrize("fixed", [False, True])
def test_missing_activity_never_counts_as_zero(fixed):
    lead = 20 if fixed else 14
    for seed in range(100):
        rng = random.Random(seed)
        ids = [str(i) for i in range(100)]
        rng.shuffle(ids)
        rows = [
            {"atom_id": key, "utility_score": 1 - i / 100} for i, key in enumerate(ids)
        ]
        atoms = {
            key: {
                "atom_id": key,
                "volume_24h": None if i < lead + 3 else (0 if i < lead + 6 else 2),
                "story_cluster_id": key,
                "p_market": 0.04 if lead + 6 <= i < lead + 10 else 0.55,
                "atom_kind": "field_market"
                if lead + 10 <= i < lead + 13
                else "binary_market",
            }
            for i, key in enumerate(ids)
        }
        selected, _ = stage_batches._select_batch_1_singles(
            {
                "B1_Discover_Incumbent": rows,
                "B0_Random": rows,
                "E1_SingleStack": rows,
                "B2_FunRank_Hashed": rows,
            },
            atoms,
            rng,
            fixed_baseline=fixed,
        )
        assert [
            item["atom_id"] for item in selected if item["sub_tag"] == "zero_vol24h"
        ] == ids[lead + 3 : lead + 6]


def test_unanswered_offers_survive_inventory_refresh(tmp_path):
    from contextlib import closing
    from tests.test_research_cli import (
        _grow_catalog,
        _build_fixture_catalog,
        _FIXTURE_AS_OF,
    )
    from tools.research_loop.exposure import offer_components

    catalog = _build_fixture_catalog(tmp_path / "original.sqlite")
    _grow_catalog(catalog, "sample", 256)
    first = tmp_path / "first"
    atomize.atomize_catalog(catalog, first, as_of_iso=_FIXTURE_AS_OF)
    with closing(init_warehouse(first)) as conn, conn:
        blocked, _ = offer_components(conn, "other")
        members = [
            aid
            for aid, story in conn.execute(
                "SELECT atom_id,story_cluster_id FROM market_atoms WHERE source='fixture' AND book_valid AND taste_valid "
                "AND atom_kind='binary_market' AND cv_fold BETWEEN 0 AND 4 ORDER BY atom_id"
            )
            if story not in blocked
        ][:50]
        assert len(members) == 50
        study = {
            "grader_id": "grader1",
            "cards": [{"atom_ids": [a], "right_atom_ids": []} for a in members],
        }
        conn.execute(
            "INSERT INTO run_metadata VALUES('prospective_v1_1',?,'t')",
            (json.dumps(study),),
        )
    absent = _build_fixture_catalog(tmp_path / "without.sqlite")
    prior = tmp_path / "prior"
    atomize.atomize_catalog(
        absent, prior, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=first
    )
    _grow_catalog(catalog, "extra", 1, offset=400)
    child = tmp_path / "child"
    atomize.atomize_catalog(
        catalog, child, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=prior
    )
    with closing(init_warehouse(child)) as conn, conn:
        ids = dict(conn.execute("SELECT atom_id,story_cluster_id FROM market_atoms"))
        seen, _ = offer_components(conn, "grader1", current_batch=1)
        other, _ = offer_components(conn, "other")
        assert sum(ids[a] in seen for a in members) == 50
        assert sum(ids[a] in other for a in members) == 0
        conn.execute("DELETE FROM run_metadata WHERE key='prior_offers_v1'")
        with pytest.raises(ValueError, match="predecessor exposures"):
            offer_components(conn, "grader1")


@pytest.mark.parametrize("ids", [[1, 2], [2, 1]])
def test_reserved_bundle_member_never_relies_on_position(ids):
    from tools.research_loop.reconcile import _resolve_item_to_cluster

    atoms = {1: ("reserve", "x", None, 1), 2: ("dev", "y", 2, 0)}
    members, _, _, fold, held = _resolve_item_to_cluster(
        "bundle:fixture",
        ids,
        [],
        {},
        atoms,
        {},
        dict(key_to_id={}, norm_title_to_id={}),
    )
    assert set(members) == {"dev", "reserve"}
    assert held == 1 and fold is None


@pytest.mark.parametrize("old_role", ["primary", "secondary"])
@pytest.mark.parametrize("new_role", ["primary", "secondary"])
def test_late_entity_inherits_reserve_and_unanswered_exclusions(tmp_path, old_role, new_role):
    from contextlib import closing
    from tests.test_research_cli import (
        _grow_catalog,
        _build_fixture_catalog,
        _FIXTURE_AS_OF,
    )

    rng = random.Random(48706)
    names = [
        " ".join("".join(rng.choices(string.ascii_lowercase, k=8)) for _ in range(2))
        for _ in range(256)
    ]
    original, new = tmp_path / "first", tmp_path / "second"
    prior = None
    for i, path in enumerate((original, new)):
        catalog = _build_fixture_catalog(tmp_path / f"catalog{i}")
        _grow_catalog(catalog, f"fixture{i}-", 256)
        with closing(sqlite3.connect(catalog)) as db, db:
            db.executemany(
                "UPDATE markets SET source=?, category=?, market_title=? WHERE market_id=?",
                [
                    (
                        f"venue{i}",
                        ("weather", "science")[i],
                        ("Will it rain in ", "Will a lab open in ")[i]
                        + name.split()[i]
                        + "?",
                        100 + j,
                    )
                    for j, name in enumerate(names)
                ],
            )
        atomize.atomize_catalog(
            catalog, path, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=prior
        )
        with closing(init_warehouse(path)) as db, db:
            members = list(
                db.execute(
                    "SELECT atom_id,story_cluster_id,is_sealed_eval FROM market_atoms "
                    "WHERE source=? ORDER BY market_id",
                    (f"venue{i}",),
                )
            )
            assert len(members) == len(names)
            # Entities appear only after the source catalog has been atomized.
            role = (old_role, new_role)[i]
            db.executemany(
                f"INSERT INTO atom_semantics(atom_id,model_version,{role}_entity) VALUES(?,'fixture',?)",
                [(m[0], n) for m, n in zip(members, names, strict=True)],
            )
            if not i:
                reserved = {j for j, m in enumerate(members) if m[2]}
                offered = set(sorted(set(range(256)) - reserved)[:50])
                study = {
                    "grader_id": "fixture-a",
                    "cards": [
                        {"atom_ids": [members[j][0]], "right_atom_ids": []}
                        for j in offered
                    ],
                }
                db.execute(
                    "INSERT INTO run_metadata VALUES('prospective_v1_1',?,'t')",
                    (json.dumps(study),),
                )
                prior = path
                continue
            current = {j for j, m in enumerate(members) if not m[2]}
            assert current & reserved and current & offered
            for grader in ("fixture-a", "fixture-b"):
                blocked, _ = offer_components(db, grader)
                actual = {j for j in current if members[j][1] in blocked}
                expected = reserved | (offered if grader == "fixture-a" else set())
                assert actual == current & expected
            db.execute(
                "DELETE FROM story_membership WHERE identity_digest=(SELECT min(identity_digest) FROM story_membership)"
            )
            with pytest.raises(ValueError, match="split registry"):
                offer_components(db, "fixture-a")


@pytest.mark.parametrize("reverse", [True, False])
def test_previously_unresolved_comparisons_block_both_sides_on_return(
    tmp_path, reverse
):
    from contextlib import closing
    from tests.test_research_cli import (
        _grow_catalog,
        _build_fixture_catalog,
        _FIXTURE_AS_OF,
    )

    prior = None
    for i in range(3):
        catalog = _build_fixture_catalog(tmp_path / f"catalog{i}")
        wh = tmp_path / f"warehouse{i}"
        if i != 1:
            _grow_catalog(catalog, "left", 50)
        if i == 2:
            _grow_catalog(catalog, "right", 50, offset=100)
            with closing(sqlite3.connect(catalog)) as db, db:
                db.execute(
                    "UPDATE markets SET market_title=replace(market_title,'bloom','sprout') "
                    "WHERE market_external_id LIKE 'right%'"
                )
        atomize.atomize_catalog(
            catalog, wh, as_of_iso=_FIXTURE_AS_OF, prior_warehouse=prior
        )
        prior = wh
        if not i:
            rows = []
            for j in range(50):
                row = _comparison()
                row["item_key"] = row["shown"]["item_key"] = f"choice-{j}"
                left, right = f"fun:fixture:left{j}", f"fun:fixture:right{j}"
                if reverse:
                    left, right = right, left
                row["shown"]["comparison"].update(left_keys=[left], right_keys=[right])
                row["position"] = row["shown"]["position"] = j + 1
                if j == 0:
                    row["shown"]["position"] = 2
                elif j == 2:
                    row["shown"]["card"] = None
                elif j % 2:
                    # Even an unusable ballot must not erase a prior exposure.
                    row["shown"]["card"]["card_b"]["titles"] = []
                rows.append(row)
            file = tmp_path / "choice.json"
            file.write_text(
                json.dumps(
                    dict(
                        grades=rows,
                        count=50,
                        total=50,
                        offset=0,
                        limit=50,
                        has_more=False,
                    )
                )
            )
            reconcile_all_grades(
                wh,
                tmp_path / "empty.sqlite",
                sources_config={"comparisons_861": file},
                founder_id="fixture-a",
            )
        with closing(init_warehouse(wh)) as db:
            if i == 1:
                carried = json.loads(
                    db.execute(
                        "SELECT value_json FROM run_metadata WHERE key='prior_offers_v1'"
                    ).fetchone()[0]
                )
                assert sum(k.startswith("fun:") for g, k in carried) == 100
            if i == 2:
                a, _ = offer_components(db, "fixture-a")
                b, _ = offer_components(db, "fixture-b")
                for side in ("left", "right"):
                    stories = {
                        m[0]
                        for m in db.execute(
                            "SELECT story_cluster_id FROM market_atoms WHERE source='fixture' "
                            "AND is_sealed_eval=0 AND external_id LIKE ?",
                            (side + "%",),
                        )
                    }
                    assert len(stories) >= 25
                    assert stories <= a and not stories & b
