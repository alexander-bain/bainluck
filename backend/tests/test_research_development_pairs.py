"""In-memory development records. The score alone cannot establish ordinary status."""

import json
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.research_loop import development_pairs as dev
from tools.research_loop import residual_synergy as rs
from tools.research_loop.schema import SCHEMA_SQL, sha256_json
from tools.research_loop.single_engine import MarketItem


def fixture(n):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    offers = {}
    atoms = {}
    catalog = []

    def stamp(h):
        return f"2020-01-01T0{h}:00:00Z"

    def save(uid, keys, display, grade, whole):
        conn.execute(
            """insert into unified_judgments(judgment_uid,grader_id,is_founder,graded_at,
            as_of_snapshot_id,surface,slate_id,population_regime,judgment_type,target_kind,item_key,
            atom_ids_json,shown_text_json,raw_grade,canonical_grade,ordinal_target,
            story_cluster_id,cv_fold,source_file) values (?,'fixture',1,?,'snap',?,'trial','dev',
            'ordinal_5',?,?,?,?,?,?,?,?,0,'fixture')""",
            (
                uid,
                stamp(4),
                "label_private_draft" if whole else "label_triage",
                "combination" if whole else "single_atom",
                uid,
                json.dumps(keys),
                json.dumps(display),
                grade,
                grade,
                {"great": 2, "keep": 1, "dull": 0}[grade],
                keys[0],
            ),
        )

    for i in range(n):
        legs = []
        for s in ("a", "b"):
            k = f"{s}{i}"
            p = 0.45 if s == "a" else 0.62
            atoms[k] = MarketItem(
                k,
                k,
                k,
                source="fixture",
                external_id=k,
                story_cluster_id=k,
                snapshot_id="snap",
                snapshot_exported_at=stamp(0),
                p_market=p,
                cv_fold=0,
            )
            legs.append(rs.Leg(k, k, k, s, s, 0.8 if i % 2 else 0.1, p, 0.5))
            save(k, [k], {"title": k}, "great" if i == 0 else "keep", False)
        catalog.extend(legs)
        uid = f"slot{i}"
        shown = {"prompt": "Choose a side", "member_titles": [x.key for x in legs]}
        offers[uid] = dev.Offer(
            uid,
            rs.Pair(*legs, 0.2),
            i / (n + 1),
            sha256_json(shown),
            "fixture",
            "snap",
            "trial",
            uid,
            stamp(1),
            stamp(2),
            True,
        )
        save(uid, shown["member_titles"], shown, ("great", "keep", "dull")[i % 3], True)
    return {
        "conn": conn,
        "grader": "fixture",
        "catalog": catalog,
        "atoms": atoms,
        "offers": offers,
        "pins": {k: v.digest() for k, v in offers.items()},
    }


def test_within_fold_direct_evidence():
    pytest.importorskip("numpy")
    data = fixture(150)
    report = dev.benchmark(**data)
    assert report["ordinary"]["pairs"] == 149
    assert report["missing_part_grades"] == 0
    for name in ("overall", "ordinary"):
        part = report[name]
        assert part["comparable_folds"] == part["top20_folds"] == 5
        assert len(part["methods"]) == 3
        for value in part["methods"].values():
            assert 0 <= value["auc"] <= 1
            assert sum(value[k] for k in ("great", "keep", "dull")) == pytest.approx(20)
        assert 0 <= part["discordance"]["previous"]["p_value_one_sided"] <= 1
    data["catalog"].reverse()
    assert dev.benchmark(**data) == report


def test_unknown_does_not_mean_ordinary():
    data = fixture(2)
    data["conn"].execute(
        "update unified_judgments set shown_text_json='{}' where judgment_uid='a1'"
    )
    r = dev.benchmark(**data)
    assert r["overall"]["pairs"] == 2 and r["ordinary"]["pairs"] == 0
    assert r["overall"]["missing_slots"] == 98 and r["ordinary"]["missing_slots"] == 100
    assert r["ordinary"]["comparable_folds"] == 0 and r["missing_part_grades"] == 1
    assert not r["overall"]["methods"]


@pytest.mark.parametrize(
    "change",
    [
        "shown_text_json='{}'",
        "is_sealed_eval=1",
        "grader_id='Fixture'",
        "surface='label_fun_choice'",
        "canonical_grade='dull'",
        "graded_at='2020-01-01T01:00:00Z'",
        "right_atom_ids_json='[\"b0\"]'",
        'atom_ids_json=\'["b0","a0"]\'',
        "slate_id='label-claim'",
    ],
)
def test_assignment_mutations(change):
    data = fixture(1)
    data["conn"].execute(
        "update unified_judgments set " + change + " where judgment_uid='slot0'"
    )
    assert dev.benchmark(**data)["overall"]["pairs"] == 0


def test_frozen_and_reserved():
    data = fixture(1)
    offer = data["offers"]["slot0"]
    data["offers"]["slot0"] = replace(offer, previous_e2=0.9)
    assert dev.benchmark(**data)["unverified"] == 1
    data["offers"]["slot0"] = offer
    data["catalog"].append(
        replace(offer.pair.b, key="retired", story="old", reserved=True)
    )
    with pytest.raises(ValueError, match="held"):
        dev.benchmark(**data)


def test_missing_rejected_and_out_of_scope_are_distinct():
    pytest.importorskip("numpy")
    data = fixture(150)
    data["conn"].execute(
        "delete from unified_judgments where target_kind='combination' and cast(substr(judgment_uid,5) as integer)>=110"
    )
    partial = dev.benchmark(**data)
    assert partial["whole"] == {
        "offered": 150,
        "verified": 110,
        "missing": 40,
        "rejected": 0,
        "conditional": True,
    }
    assert partial["overall"]["missing_slots"] == 0
    assert partial["overall"]["comparable_folds"] == 5
    assert partial["ordinary"]["whole"]["missing"] == 40
    for i in range(110, 150):
        data["pins"].pop(f"slot{i}")
        data["offers"].pop(f"slot{i}")
    full = dev.benchmark(**data)
    assert full["overall"]["methods"] == partial["overall"]["methods"]
    assert full["whole"] == {
        "offered": 110,
        "verified": 110,
        "missing": 0,
        "rejected": 0,
        "conditional": False,
    }
    data["conn"].execute(
        "update unified_judgments set shown_text_json='{}' where judgment_uid='slot5'"
    )
    assert dev.benchmark(**data)["whole"] == {
        "offered": 110,
        "verified": 109,
        "missing": 0,
        "rejected": 1,
        "conditional": True,
    }


def test_whole_nonresponse_keeps_denominator():
    pytest.importorskip("numpy")
    data = fixture(150)
    data["conn"].execute(
        "delete from unified_judgments where target_kind='combination' and canonical_grade='dull'"
    )
    report = dev.benchmark(**data)
    assert report["whole"]["missing"] == 50 and report["whole"]["conditional"]
    assert report["overall"]["missing_slots"] == 0
    for i in (2, 5):
        uid = f"slot{i}"
        data["offers"][uid] = replace(data["offers"][uid], grader="someone-else")
        data["pins"][uid] = data["offers"][uid].digest()
    assert dev.benchmark(**data)["whole"]["missing"] == 48
