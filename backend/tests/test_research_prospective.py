"""Ephemeral warehouse fixtures only. Never offer or grade actual cards."""

from __future__ import annotations

import json
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.research_loop import combo_verification
from tools.research_loop import prospective as pro
from tools.research_loop.schema import init_warehouse, sha256_json
from tools.research_loop.stage_batches import (
    BATCH_1_ID,
    BATCH_2_ID,
    stage_batches_1_and_2,
)


def write(path, value):
    path.write_text(json.dumps(value))
    return path


def make_plan(batch, *, proposal=None, cards=None):
    plan = {
        "batch": batch,
        "assignment_id": f"label-drafts-experiment-{batch}",
        "snapshot_id": "fixture",
        "grader_id": "test-grader",
        "is_founder": True,
    }
    if proposal:
        plan["proposal_sha256"] = proposal
    else:
        plan["cards"] = cards
    digest = sha256_json(plan)
    plan["receipts"] = {
        role: {
            "reviewer": role,
            "plan_sha256": digest,
            **dict.fromkeys(pro.CHECKS, True),
        }
        for role in ("E", "Checker")
    }
    return plan


@pytest.fixture
def warehouse(tmp_path):
    path = tmp_path / "research.sqlite"
    with closing(init_warehouse(path)) as conn, conn:
        conn.execute(
            "INSERT INTO catalog_snapshots VALUES('fixture','2026-06-14T00:00:00+00:00','test',100,0,NULL)"
        )
        conn.executemany(
            """INSERT INTO market_atoms
         (atom_id,snapshot_id,source,external_id,atom_kind,raw_title,canonical_proposition,
         book_valid,taste_valid,twin_equivalence_id,entailment_group_id,story_cluster_id,cv_fold)
         VALUES(?,'fixture','toy',?,'binary_market',?,'sample',1,1,?,?,?,1)""",
            [(str(i), str(i), f"item {i}", str(i), str(i), str(i)) for i in range(100)],
        )
    return path


def proposals(path):
    ranks = {}
    for i, model in enumerate(
        ("B0_Random", "B1_Discover_Incumbent", "B2_FunRank_Hashed", "E1_SingleStack")
    ):
        order = list(range(100))[:: 1 if i % 2 else -1]
        ranks[model] = [
            {
                "atom_id": str(n),
                "predicted_grade": "great" if rank < 5 else "keep",
                "utility_score": 1 - rank / 100,
            }
            for rank, n in enumerate(order)
        ]
    result = stage_batches_1_and_2(
        path, path.parent, single_rankings=ranks, combo_candidates=[]
    )
    assert result["batch_2"]["status"] == "underfilled"
    assert not Path(path.parent / "proposal_batch_2_combos_blind_deck.json").exists()
    key = json.loads(Path(result["batch_1"]["private_key_path"]).read_text())
    return make_plan(1, proposal=key["proposal_sha256"])


def export(path, batch, grades):
    with closing(init_warehouse(path)) as conn:
        study = pro._get(conn, pro._study(batch))
    now = datetime.now(UTC).isoformat()
    return {
        **{k: study[k] for k in pro.IDENTITY},
        "manifest_sha256": sha256_json(study),
        "grades": [
            {
                **{k: c[k] for k in pro.BIND},
                "raw_grade": g,
                "graded_at": now,
                "offered_at": now,
            }
            for c, g in zip(study["cards"], grades, strict=True)
        ],
    }


def test_replay_and_complete_export(warehouse, tmp_path):
    plan = proposals(warehouse)
    assert proposals(warehouse) == plan
    args = {"batch": 1, "plan_path": write(tmp_path / "plan", plan)}
    lock = pro.freeze_batch(warehouse, tmp_path, **args)
    assert lock == pro.freeze_batch(warehouse, tmp_path, **args)
    assert lock["predictions_logged"] == 200
    blind = (tmp_path / "study_1_blind.json").read_text()
    assert all(
        s not in blind
        for s in (
            "sampling_propensity",
            "predictions",
            "acquisition_arm",
            "grader_id",
            "atom_ids",
        )
    )
    grades = export(warehouse, 1, ["great", "keep", "dull", "fix", "drop"] * 10)
    invalid = grades["grades"].pop()
    with pytest.raises(ValueError, match="complete"):
        pro.evaluate_batch(
            warehouse, batch=1, grades_path=write(tmp_path / "bad", grades)
        )
    grades["grades"].append(invalid)
    for key, value in (
        ("grader_id", "other"),
        ("display", {}),
        ("surface", "label_claim"),
        ("atom_ids", []),
        ("raw_grade", "invalid"),
        ("offered_at", lock["frozen_at"]),
        ("position", 2),
    ):
        bad = {**grades, "grades": [*grades["grades"][:-1], {**invalid, key: value}]}
        with pytest.raises(ValueError):
            pro.evaluate_batch(
                warehouse, batch=1, grades_path=write(tmp_path / "bad", bad)
            )
    with closing(init_warehouse(warehouse)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM unified_judgments").fetchone()[0] == 0
    result = pro.evaluate_batch(
        warehouse, batch=1, grades_path=write(tmp_path / "grades", grades)
    )
    assert result == pro.evaluate_batch(
        warehouse, batch=1, grades_path=tmp_path / "grades"
    )
    single = result["by_shape"]["single"]
    assert single["counts"] == dict.fromkeys(pro.GRADES, 10)
    assert len(single["discordant"]) == 6
    assert sum(single["hajek"].values()) == pytest.approx(1)
    invalid["raw_grade"] = "great"
    with pytest.raises(ValueError, match="changed"):
        pro.evaluate_batch(
            warehouse, batch=1, grades_path=write(tmp_path / "bad", grades)
        )
    with closing(init_warehouse(warehouse)) as conn, conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM unified_judgments").fetchone()[0] == 50
        )
        from tools.research_loop.single_engine import load_training_dataset

        assert not load_training_dataset(conn)["items"]
        assert (
            len(
                load_training_dataset(
                    conn, grader_id="test-grader", include_completed_refit=True
                )["items"]
            )
            == 50
        )
        assert len(pro.completed_for_refit(conn, "test-grader")) == 50
        assert pro.completed_for_refit(conn, "other") == set()
        conn.execute("SAVEPOINT damaged")
        conn.execute("UPDATE unified_judgments SET sample_weight=4")
        with pytest.raises(ValueError, match="changed study"):
            pro.completed_for_refit(conn, "test-grader")
        conn.execute("ROLLBACK TO damaged")
        conn.execute(
            "UPDATE prospective_predictions SET p_great=1 WHERE batch_id=?",
            (pro._study(1),),
        )
    with pytest.raises(ValueError, match="predictions changed"):
        pro.evaluate_batch(warehouse, batch=1, grades_path=tmp_path / "grades")


def test_refuse_unchecked_sealed_or_changed_proposal(warehouse, tmp_path):
    plan = proposals(warehouse)

    def attempt():
        return pro.freeze_batch(
            warehouse, tmp_path, batch=1, plan_path=write(tmp_path / "plan", plan)
        )

    plan["receipts"]["Checker"]["eligibility"] = False
    with pytest.raises(ValueError, match="receipt"):
        attempt()
    plan["receipts"]["Checker"]["eligibility"] = True
    with closing(init_warehouse(warehouse)) as conn, conn:
        conn.execute("UPDATE market_atoms SET is_sealed_eval=1")
    with pytest.raises(ValueError, match="held out"):
        attempt()
    with closing(init_warehouse(warehouse)) as conn, conn:
        conn.execute("UPDATE market_atoms SET is_sealed_eval=0")
        conn.execute(
            "UPDATE prospective_predictions SET utility_score=99 WHERE batch_id=?",
            (BATCH_1_ID,),
        )
    with pytest.raises(ValueError, match="proposal forecasts changed"):
        attempt()
    with pytest.raises(ValueError, match="incompatible"):
        proposals(warehouse)


def card(i, ids, right=None):
    def side(atoms):
        d = {"prompt": "fixture"}
        if len(atoms) > 1:
            d["member_titles"] = [f"item {a}" for a in atoms]
        return d

    return {
        "card_id": str(i),
        "position": i,
        "surface": "label_fun_choice" if right else "label_private_draft",
        "atom_ids": ids,
        "right_atom_ids": right or [],
        "target_key": ids[0] if not right and len(ids) == 1 else f"key{i}",
        "display": {"left": side(ids), "right": side(right)} if right else side(ids),
        "acquisition_arm": "G2",
        "generator": "G2_persona_crossroads",
        "sampling_propensity": 1,
        "predictions": {
            "model": {
                "rank_in_universe": i,
                "utility_score": 0.25,
                "predicted_grade": "left" if right else "keep",
            }
        },
    }


@pytest.fixture
def graded_components(warehouse, tmp_path, monkeypatch):
    whole = card(1, ["1", "2"])
    whole["predictions"]["model"].update(
        w1_score=4, w1_vector_json=json.dumps({"a": 1, "b": 1, "c": 1, "d": 1, "e": 0})
    )
    with closing(init_warehouse(warehouse)) as conn, conn:
        f = whole["predictions"]["model"]
        f.update(p_playable=None, p_great=None)
        conn.execute(
            "INSERT INTO prospective_predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "proposal",
                BATCH_2_ID,
                "model",
                "2026-06-14",
                "fixture",
                "combination",
                whole["target_key"],
                None,
                None,
                f["utility_score"],
                f["predicted_grade"],
                f["w1_score"],
                f["w1_vector_json"],
                1,
                whole["acquisition_arm"],
                1,
                whole["generator"],
            ),
        )
        pro._put(conn, "proposal:" + BATCH_2_ID, [whole], "2026-06-14")
    parent = make_plan(2, proposal=sha256_json([whole]))
    args = {"batch": 2, "size": 1, "plan_path": write(tmp_path / "plan", parent)}
    with pytest.raises(ValueError, match="Tier-2"):
        pro.freeze_batch(warehouse, tmp_path, **args)
    key = ("key1", ("1", "2"))
    monkeypatch.setattr(
        combo_verification, "verified_bindings", lambda _: {key: "verified"}
    )
    monkeypatch.setattr(
        combo_verification,
        "verified_display_sha",
        lambda _: {key: sha256_json(whole["display"])},
    )
    pro.freeze_batch(warehouse, tmp_path, **args)
    duel = {
        **card(3, ["1", "2"], ["1"]),
        "strongest_atom_id": "1",
        "strongest_model": "model",
    }
    child = make_plan(3, cards=[card(1, ["1"]), card(2, ["2"]), duel])
    args = {"batch": 3, "size": 3, "plan_path": write(tmp_path / "plan3", child)}
    with pytest.raises(ValueError, match="prior batch"):
        pro.freeze_batch(warehouse, tmp_path, **args)
    result = pro.evaluate_batch(
        warehouse,
        batch=2,
        grades_path=write(tmp_path / "grades", export(warehouse, 2, ["great"])),
    )
    assert result["by_shape"]["pair"]["counts"] == {"great": 1}
    pro.freeze_batch(warehouse, tmp_path, **args)
    result = pro.evaluate_batch(
        warehouse,
        batch=3,
        grades_path=write(
            tmp_path / "grades", export(warehouse, 3, ["keep", "dull", "neither"])
        ),
    )
    return result


def test_verified_combination_and_separate_component_duel(graded_components):
    result = graded_components
    assert result["whole_given_ordinary_parts"] == {"pair": {"great": 1}}
    assert result["by_shape"]["single"]["counts"] == {"keep": 1, "dull": 1}
    assert result["whole_vs_part"]["votes"] == {"both": 1}


def test_factorial_and_same_snapshot_discover(warehouse, tmp_path, graded_components):
    cards = []
    for i in range(6):
        atoms = [str(30 + 3 * i + j) for j in range(3)]
        for style in ("a", "b"):
            for level in ("easy", "hard"):
                for n in (2, 3):
                    c = card(len(cards) + 1, atoms[:n])
                    c.update(
                        shown_wording_style=style,
                        difficulty=level,
                        block_id=f"block-{i}",
                    )
                    c["display"]["prompt"] = f"item {style} {level} {n}"
                    cards.append(c)
    for i in range(2):
        cards.append(
            {
                **card(len(cards) + 1, [str(18 + i * 2), str(19 + i * 2)]),
                "acquisition_arm": "reference",
            }
        )
    corrupt = [
        *cards[:1],
        {**cards[1], "difficulty": "easy", "shown_wording_style": "invalid"},
        *cards[2:],
    ]
    with pytest.raises(ValueError):
        pro.freeze_batch(
            warehouse,
            tmp_path,
            batch=4,
            plan_path=write(tmp_path / "bad", make_plan(4, cards=corrupt)),
        )
    pro.freeze_batch(
        warehouse,
        tmp_path,
        batch=4,
        plan_path=write(tmp_path / "plan4", make_plan(4, cards=cards)),
    )
    result = pro.evaluate_batch(
        warehouse,
        batch=4,
        grades_path=write(tmp_path / "g4", export(warehouse, 4, ["keep"] * 50)),
    )
    assert len(result["factorial"]) == 8 and all(
        c["counts"] == {"keep": 6} for c in result["factorial"]
    )
    assert not result["by_shape"]
    assert all(v["discordant_blocks"] == 0 for v in result["factor_effects"].values())

    duels = []
    for i, side in enumerate(("left", "right")):
        c = card(i + 1, [str(22 + i)], [str(24 + i)])
        c["display"]["left"]["prompt"] = f"challenger {i}"
        c.update(
            discover_side=side,
            discover_snapshot_id="fixture",
            discover_display_sha256=sha256_json(c["display"][side]),
        )
        duels.append(c)
    invalid = [duels[0], {**duels[1], "discover_snapshot_id": "other"}]
    with pytest.raises(ValueError):
        pro.freeze_batch(
            warehouse,
            tmp_path,
            batch=5,
            size=2,
            plan_path=write(tmp_path / "bad", make_plan(5, cards=invalid)),
        )
    pro.freeze_batch(
        warehouse,
        tmp_path,
        batch=5,
        size=2,
        plan_path=write(tmp_path / "plan5", make_plan(5, cards=duels)),
    )
    result = pro.evaluate_batch(
        warehouse,
        batch=5,
        grades_path=write(
            tmp_path / "g5", export(warehouse, 5, ["interesting", "shareable"])
        ),
    )
    assert result["model_vs_discover"] == {
        "votes": {"challenger": 2},
        "decisive_n": 2,
        "hajek_decisive_win_rate": 1.0,
        "exact_p_greater": 0.25,
    }


def test_cold_preview_is_separate_from_development_studies(warehouse, tmp_path):
    ranks = {
        name: [
            {"atom_id": str(i), "utility_score": 1 - i / 100, "predicted_grade": "keep"}
            for i in range(100)
        ]
        for name in ("B0_Random", "B1_Discover_Incumbent")
    }
    args = {"single_rankings": ranks, "combo_candidates": [], "fixed_baseline": True}
    result = stage_batches_1_and_2(warehouse, tmp_path, **args)
    assert result["predictions_logged"] == 100
    cold = result["batch_1"]
    assert cold["status"] == "cold_preview" and "batch_2" not in result
    assert cold["arm_counts"] == {
        "fixed_incumbent": 20,
        "blind_spot_sleeper": 10,
        "random_control": 20,
    }
    assert stage_batches_1_and_2(warehouse, tmp_path, **args)["predictions_logged"] == 0
    cold_key = json.loads(Path(cold["private_key_path"]).read_text())
    warm = proposals(warehouse)
    assert warm["proposal_sha256"] != cold_key["proposal_sha256"]
    with pytest.raises(ValueError, match="mismatched proposal"):
        pro.freeze_batch(
            warehouse,
            tmp_path,
            batch=1,
            plan_path=write(
                tmp_path / "plan", make_plan(1, proposal=cold_key["proposal_sha256"])
            ),
        )
    with closing(init_warehouse(warehouse)) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM prospective_predictions").fetchone()[0]
            == 300
        )
    with pytest.raises(ValueError, match="only B1 and B0"):
        stage_batches_1_and_2(
            warehouse,
            tmp_path,
            combo_candidates=[],
            single_rankings={**ranks, "E1_SingleStack": []},
            fixed_baseline=True,
        )


def test_matched_controls_require_distinct_selected_anchors():
    import random
    from types import SimpleNamespace

    from tools.research_loop.stage_batches import _select_batch_2_combos

    atoms = [
        {
            "atom_id": str(i),
            "p_market": i / 100,
            "familiarity_score": 2,
            "volume_24h": 500 if i == 6 else 1,
        }
        for i in range(10)
    ]

    def pair(i):
        return SimpleNamespace(
            combo_id=str(i),
            atom_ids=(str(i), str(i + 1)),
            generator="G2_persona_crossroads" if i == 0 else "matched_random_control",
        )

    selected = _select_batch_2_combos(
        [pair(0)],
        [pair(6), pair(2), pair(4)],
        atoms,
        random.Random(2),
        require_verified=True,
    )
    assert [s["candidate"].combo_id for s in selected] == ["0", "2"]
    assert selected[-1]["match"] == {"anchor": "0", "method": "fam"}
    anchored = card(1, ["0", "1"])
    control = {**card(2, ["2", "3"]), "match": {"anchor": "key1", "method": "fam"}}
    report = pro._report(None, 2, [(anchored, "great"), (control, "keep")])
    assert report["matched_pairs"] == {
        "n": 1,
        "structured_great": 1,
        "control_great": 0,
        "discordant_n": 1,
        "exact_p_greater": 0.5,
    }


def test_handoff_requires_original_study_and_order(warehouse, tmp_path):
    from tools.research_loop.push_to_grade import bound_payload

    plan = proposals(warehouse)
    plan["assignment_id"] = "label-drafts-fixture-01"
    digest = sha256_json({k: v for k, v in plan.items() if k != "receipts"})
    for r in plan["receipts"].values():
        r["plan_sha256"] = digest
    args = {"batch": 1, "plan_path": write(tmp_path / "plan", plan)}
    with closing(pro._connect(warehouse, 1)) as conn:
        with pytest.raises(ValueError, match="outstanding"):
            bound_payload(conn, 1, {})
    pro.freeze_batch(warehouse, tmp_path, **args)
    blind = json.loads((tmp_path / "study_1_blind.json").read_text())
    with closing(pro._connect(warehouse, 1)) as conn:
        drafts = bound_payload(conn, 1, blind)["drafts"]
        assert len(drafts) == 50
        assert [d["card"]["prompt_text"] for d in drafts] == [
            c["display"]["prompt"] for c in blind["cards"]
        ]
        for changed in [
            {**blind, "manifest_sha256": "stale"},
            {**blind, "cards": blind["cards"][1:]},
            {**blind, "cards": blind["cards"][::-1]},
            {
                **blind,
                "cards": [
                    {**c, "display": dict(c["display"], context_line="changed")}
                    for c in blind["cards"]
                ],
            },
        ]:
            with pytest.raises(ValueError, match="changed blind"):
                bound_payload(conn, 1, changed)
        with pytest.raises(ValueError, match="singles first"):
            pro._sequence(conn, dict(plan, batch=2))
        conn.execute(
            "UPDATE prospective_predictions SET utility_score=utility_score+1 WHERE batch_id=?",
            (pro._study(1),),
        )
        with pytest.raises(ValueError, match="predictions changed"):
            bound_payload(conn, 1, blind)
    pro.evaluate_batch(
        warehouse,
        batch=1,
        grades_path=write(tmp_path / "grades", export(warehouse, 1, ["keep"] * 50)),
    )
    with closing(pro._connect(warehouse, 1)) as conn:
        with pytest.raises(ValueError, match="outstanding"):
            bound_payload(conn, 1, blind)
        with pytest.raises(ValueError, match="fresh review"):
            pro._sequence(conn, dict(plan, batch=2))
        for receipt in plan["receipts"].values():
            receipt["prior_result_sha256"] = sha256_json(
                pro._get(conn, pro._study(1) + ":result")
            )
        pro._sequence(conn, dict(plan, batch=2))


def test_preserve_thresholds_complete_choices_and_hide_quotes():
    from tools.research_loop.push_to_grade import (
        build_combos_payload,
        build_singles_payload,
        _project,
    )

    for j in range(20):
        a, b = f"Above {j}%?", f"Above {j + 1}%?"
        row = {"card_id": "sample", "prompt": a + " (38%)", "quote": 0.38}
        assert (
            build_singles_payload({"cards": [row]})["drafts"][0]["card"]["prompt_text"]
            == a
        )
        combo = dict(row, member_titles=[a + " (22%)", b + " (27%)"])
        card = build_combos_payload({"cards": [combo]})["drafts"][0]["card"]
        assert card["sub_text"] == f"A) {a}\nB) {b}"
        assert "quote" not in card
        with pytest.raises(ValueError, match="quote"):
            _project(
                [dict(card_id="sample", display=combo)],
                "label-drafts-sample",
                combo=True,
                frozen=True,
            )
        with pytest.raises(ValueError, match="category"):
            build_combos_payload({"cards": [dict(combo, headline=f"Quote {j}%")]})
        for bad in (
            [],
            [a],
            [a, b, ""],
            [a, a],
            [a, b + "…"],
            [a + "x" * 350, b + "y" * 350],
            list("ABCDEF"),
        ):
            with pytest.raises(ValueError):
                build_combos_payload({"cards": [dict(combo, member_titles=bad)]})
    for n in range(2, 6):
        row = dict(combo, member_titles=list("ABCDE"[:n]))
        assert build_combos_payload({"cards": [row]})["drafts"][0]["card"][
            "sub_text"
        ].splitlines() == [x + ") " + x for x in "ABCDE"[:n]]
