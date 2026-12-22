"""Ephemeral warehouse fixtures only. Never offer or grade actual cards."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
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


def make_plan(batch, *, proposal=None, cards=None, observation=None):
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
    if observation:
        plan["observation_sha256"] = observation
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
        conn.execute(
            "UPDATE market_atoms SET p_market=0.41, category='culture', resolution_date=?",
            ((datetime.now(UTC) + timedelta(days=90)).isoformat(),),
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
    from tools.research_loop.push_to_grade import verify_handoff

    with closing(init_warehouse(path)) as conn, conn:
        study = pro._get(conn, pro._study(batch))
        if batch == 2 and len(study["cards"]) == 1:
            # This abbreviated component test has no preceding singles study.
            pro._handoff(conn, study, create=True)
        else:
            blind = pro._read(path.parent / f"study_{batch}_blind.json")
            first = blind["cards"][0]["display"]
            if "source" not in first.get("left", first)["face"]:
                # The old adapter can replay past exports, but cannot issue
                # a new offer. Supply a synthetic historical receipt here.
                with pytest.raises(ValueError, match="explicit reader presentation"):
                    verify_handoff(conn, batch, blind)
                pro._handoff(conn, study, create=True)
            else:
                verify_handoff(conn, batch, blind)

    def instant():
        return datetime.now(UTC).isoformat()

    return {
        **{k: study[k] for k in pro.IDENTITY},
        "manifest_sha256": sha256_json(study),
        "grades": [
            {
                **{k: c[k] for k in pro.BIND},
                "raw_grade": g,
                "offered_at": instant(),
                "graded_at": instant(),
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
    with closing(init_warehouse(warehouse)) as conn:
        study = pro._get(conn, pro._study(1))
        with pytest.raises(ValueError, match="handoff"):
            pro._handoff(conn, study)
    grades = export(warehouse, 1, ["great", "keep", "dull", "fix", "drop"] * 10)
    with closing(init_warehouse(warehouse)) as conn:
        receipt = pro._handoff(conn, study)
        assert pro._handoff(conn, study, create=True) == receipt
        assert pro._time(receipt["checked_at"]) < pro._time(
            grades["grades"][0]["offered_at"]
        )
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
    assert single["paired_yield"]["judged_pool_n"] == 50
    assert len(single["paired_yield"]["comparisons"]) == 12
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


def _face(display):
    from tools.research_loop.card_faces import compile_face

    display["face"] = compile_face(
        {
            **display,
            "topic": "Culture",
            "p_market": 0.41,
            "resolution_date": (datetime.now(UTC) + timedelta(days=90)).isoformat(),
        },
        combo="member_titles" in display,
    )
    return display


def card(i, ids, right=None):
    def side(atoms):
        d = {"prompt": "fixture" if len(atoms) > 1 else f"item {atoms[0]}"}
        if len(atoms) > 1:
            d["member_titles"] = [f"item {a}" for a in atoms]
        return _face(d)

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
        lambda _: {
            key: sha256_json({k: v for k, v in whole["display"].items() if k != "face"})
        },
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
    weak = card(1, ["1"])
    weak["predictions"]["model"]["utility_score"] = 0.1
    wrong = make_plan(3, cards=[weak, card(2, ["2"]), duel])
    with pytest.raises(ValueError, match="rank inconsistent"):
        pro.freeze_batch(
            warehouse, tmp_path, batch=3, plan_path=write(tmp_path / "weak", wrong)
        )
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
                    _face(c["display"])
                    cards.append(c)
    assert not pro._position_balance(cards, 4)
    for start in range(8, len(cards), 16):
        cards[start:start+8] = reversed(cards[start:start+8])
    for pos, c in enumerate(cards, 1):
        c["position"] = pos
    assert pro._position_balance(cards, 4)
    chunks = [cards[i : i + 2] for i in range(0, 16, 2)]
    interleaved = [
        c for pair in zip(chunks[:4], chunks[4:]) for chunk in pair for c in chunk
    ]
    assert not pro._position_balance(
        [dict(c, position=i) for i, c in enumerate(interleaved, 1)], 4
    )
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
        c.update(
            discover_side=side,
            acquisition_arm="exploit_e1",
            generator="E1_SingleStack",
            discover_position=2 * i + 1,
            discover_snapshot_id="fixture",
            discover_display_sha256=sha256_json(c["display"][side]),
        )
        c["predictions"]["E1_SingleStack"] = c["predictions"].pop("model")
        duels.append(c)
    from tools.research_loop import discover_observation as observed

    with pytest.raises(ValueError, match="observed Discover"):
        pro.freeze_batch(
            warehouse,
            tmp_path,
            batch=5,
            plan_path=write(tmp_path / "unobserved", make_plan(5, cards=duels)),
        )
    spec, capture = feed_evidence(warehouse, tmp_path, duels)
    result = observed.observe(warehouse, write(tmp_path / "page", capture))
    digest = result["observation_sha256"]
    assert observed.observe(warehouse, tmp_path / "page") == result
    assert result["observed"] == 3 and result["eligible"] == 2
    assert result["excluded"] == {"game": 1}
    from copy import deepcopy

    wrong_model = deepcopy(duels)
    wrong_model[0]["predictions"] = {"B1_Discover_Incumbent": wrong_model[0]["predictions"]["E1_SingleStack"]}
    with pytest.raises(ValueError, match="missing challenger forecast"):
        pro.freeze_batch(
            warehouse, tmp_path, batch=5, size=2,
            plan_path=write(tmp_path / "unattributed", make_plan(5, cards=wrong_model, observation=digest)),
        )
    invalid = [duels[0], {**duels[1], "discover_snapshot_id": "other"}]
    with pytest.raises(ValueError):
        pro.freeze_batch(
            warehouse,
            tmp_path,
            batch=5,
            size=2,
            plan_path=write(
                tmp_path / "bad", make_plan(5, cards=invalid, observation=digest)
            ),
        )
    pro.freeze_batch(
        warehouse,
        tmp_path,
        batch=5,
        size=2,
        plan_path=write(
            tmp_path / "plan5", make_plan(5, cards=duels, observation=digest)
        ),
    )
    from tools.research_loop.push_to_grade import verify_handoff

    with closing(init_warehouse(warehouse)) as conn:
        blind = pro._read(tmp_path / "study_5_blind.json")
        if "source" in blind["cards"][0]["display"]["left"]["face"]:
            assert verify_handoff(conn, 5, blind)["count"] == 2
        else:
            with pytest.raises(ValueError, match="explicit reader presentation"):
                verify_handoff(conn, 5, blind)
        blind["cards"].reverse()
        with pytest.raises(ValueError, match="changed blind display"):
            verify_handoff(conn, 5, blind)
    result = pro.evaluate_batch(
        warehouse,
        batch=5,
        grades_path=write(
            tmp_path / "g5", export(warehouse, 5, ["interesting", "shareable"])
        ),
    )
    assert result["discover_page"] == {
        "requested": 20,
        "observed": 3,
        "eligible": 2,
        "excluded": {"game": 1},
    }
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
            score=1.0,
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
        from app.services.private_card_drafts import Card

        if {"source", "layout"} <= Card.model_fields.keys():
            drafts = bound_payload(conn, 1, blind)["drafts"]
            assert len(drafts) == 50
            assert [d["card"]["prompt_text"] for d in drafts] == [
                c["display"]["prompt"] for c in blind["cards"]
            ]
            assert all(d["card"]["source"] == "discover" for d in drafts)
        else:
            with pytest.raises(ValueError, match="explicit reader presentation"):
                bound_payload(conn, 1, blind)
            assert pro._get(conn, pro._study(1) + ":handoff") is None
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
        row = {
            "card_id": "sample",
            "prompt": a + " (38%)",
            "quote": 0.38,
            "p_market": 0.38,
            "topic": "Sports",
            "resolution_date": "2020-01-01",
        }
        assert (
            build_singles_payload({"cards": [row]})["drafts"][0]["card"]["prompt_text"]
            == a
        )
        combo = dict(row, member_titles=[a + " (22%)", b + " (27%)"])
        card = build_combos_payload({"cards": [combo]})["drafts"][0]["card"]
        assert not card["sub_text"] and [r["label"] for r in card["preview_rows"]] == [
            a,
            b,
        ]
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
        face = build_combos_payload({"cards": [row]})["drafts"][0]["card"]
        assert [r["label"] for r in face["preview_rows"]] == list("ABCDE"[:n])


def test_original_lists_credit_shared_picks_and_refuse_missing_ranks():
    records = []
    for i in range(1, 51):
        c = card(i, [str(i)])
        c["predictions"]["other"] = dict(c["predictions"]["model"])
        c["acquisition_arm"] = "first" if i <= 14 else "next"
        records.append((c, "great" if i <= 6 else "keep"))
    report = pro._measure(records)
    for pair in report["original_prefixes"]:
        assert pair["shared_slots"] == pair["cutoff"]
        assert pair["shared_great"] == 6
        assert pair["delta_great"] == 0
        assert pair["p_value_one_sided"] == 1
    # Falling back to position 21 would silently substitute a different test.
    records[0][0]["predictions"]["other"]["rank_in_universe"] = 51
    report = pro._measure(records)
    assert all(
        p["status"] == "incomplete_prefix" and "p_value_one_sided" not in p
        for p in report["original_prefixes"]
    )
    del records[0][0]["predictions"]["other"]
    report = pro._measure(records)
    assert report["coverage"]["common_scored"] == 49
    assert report["coverage"]["missing_by_model"]["other"] == 1
    assert not report["discordant"]
    assert not report["paired_yield"]["comparisons"]


def prior_vote(conn, *, left="90", right="91", grader="test-grader", grade="neither"):
    conn.execute(
        """INSERT INTO unified_judgments
       (judgment_uid,grader_id,is_founder,surface,slate_id,population_regime,
        judgment_type,target_kind,item_key,atom_ids_json,right_atom_ids_json,
        raw_grade,canonical_grade,story_cluster_id,source_file)
        VALUES('prior',?,1,'label_fun_choice','prior','archive','pairwise_pref',
               'single_atom','candidate',?,?,?,?,?,'fixture')""",
        (
            grader,
            json.dumps([left]),
            json.dumps([right]),
            grade,
            pro.decode_grade("label_fun_choice", grade),
            left,
        ),
    )


@pytest.mark.parametrize("grade", ["shareable", "interesting", "dull", "neither"])
@pytest.mark.parametrize("side", ["left", "right"])
def test_exclude_exposed_members_and_transitive_entities(
    warehouse, tmp_path, grade, side
):
    from tools.research_loop.exposure import offer_components

    with closing(init_warehouse(warehouse)) as conn, conn:
        prior_vote(conn, grade=grade, **{side: "0"})
        conn.execute("UPDATE market_atoms SET alias_subject_id='X-Y' WHERE atom_id='0'")
        conn.execute("UPDATE market_atoms SET alias_subject_id='B Z' WHERE atom_id='1'")
        conn.execute(
            "INSERT INTO atom_semantics(atom_id,model_version,primary_entity) VALUES ('1','toy','x y'),('2','toy','B-Z')"
        )
        assert {"0", "1", "2"} <= offer_components(conn, "test-grader")[0]
        assert not offer_components(conn, "another")[0]
    plan = proposals(warehouse)
    with closing(pro._connect(warehouse, 1)) as conn:
        assert all(
            not set(c["atom_ids"]) & {"0", "1", "2", "90", "91"}
            for c in pro._get(conn, "proposal:" + BATCH_1_ID)
        )
    pro.freeze_batch(
        warehouse, tmp_path, batch=1, plan_path=write(tmp_path / "plan", plan)
    )


@pytest.mark.parametrize("bad", ["TBD", "N/A", "\u200b", "?", "—", "<placeholder>"])
def test_no_placeholder_prompt_or_option(bad):
    from tools.research_loop.push_to_grade import (
        build_combos_payload,
        build_singles_payload,
    )

    with pytest.raises(ValueError):
        build_singles_payload({"cards": [{"card_id": "c", "prompt": bad}]})
    with pytest.raises(ValueError):
        build_combos_payload(
            {
                "cards": [
                    {
                        "card_id": "c",
                        "prompt": "Which event?",
                        "member_titles": ["A usable first option", bad],
                    }
                ]
            }
        )


@pytest.mark.parametrize(
    "change", ["sealed", "invalid", "resolved", "game", "earlier", "subject"]
)
def test_delivery_rechecks_all_positions_after_freeze(warehouse, tmp_path, change):
    from tools.research_loop.push_to_grade import bound_payload

    plan = proposals(warehouse)
    args = {"batch": 1, "plan_path": write(tmp_path / "plan", plan)}
    lock = pro.freeze_batch(warehouse, tmp_path, **args)
    blind = json.loads((tmp_path / "study_1_blind.json").read_text())
    grades = export(warehouse, 1, ["keep"] * 50)
    ids = [row["atom_ids"][0] for row in grades["grades"]]
    with closing(init_warehouse(warehouse)) as conn, conn:
        conn.row_factory = sqlite3.Row
        for i, aid in enumerate(ids):
            conn.execute("SAVEPOINT one")
            if change == "earlier":
                prior_vote(
                    conn,
                    left=next(str(j) for j in range(100) if str(j) not in ids),
                    right=aid,
                )
            elif change == "subject":
                conn.execute(
                    "UPDATE market_atoms SET alias_subject_id='duplicate' WHERE atom_id in (?,?)",
                    (aid, ids[(i + 1) % 50]),
                )
            else:
                clause = {
                    "sealed": "is_sealed_eval=1",
                    "invalid": "book_valid=0",
                    "game": "event_linked=1",
                    "resolved": "resolution_date='2000-01-01T00:00:00Z'",
                }[change]
                conn.execute(
                    f"UPDATE market_atoms SET {clause} WHERE atom_id=?", (aid,)
                )
            with pytest.raises(ValueError):
                bound_payload(conn, 1, blind)
            if i == 49:
                conn.execute("RELEASE one")
                break
            conn.execute("ROLLBACK TO one")
            conn.execute("RELEASE one")
    with pytest.raises(ValueError):
        pro.freeze_batch(warehouse, tmp_path, **args)
    with pytest.raises(ValueError):
        pro.evaluate_batch(
            warehouse, batch=1, grades_path=write(tmp_path / "return", grades)
        )
    with closing(pro._connect(warehouse, 1)) as conn:
        assert pro._lock_rows(conn, pro._get(conn, pro._study(1))) == lock


def test_components_precommitted_without_outcomes_and_no_partial_members():
    cards = [
        {
            "atom_ids": [str(2 * i), str(2 * i + 1)],
            "answer": "great" if i < 12 else "keep",
        }
        for i in range(50)
    ]
    expected = pro.component_sample(cards)
    assert expected["slots"] == 48 and expected["unfilled"] == 2
    assert len(expected["blocks"]) == 16
    for start in range(50):
        swapped = [
            dict(c, answer="great" if (i - start) % 50 < 12 else "keep")
            for i, c in enumerate(cards)
        ]
        assert pro.component_sample(swapped[start:] + swapped[:start]) == expected
    cards[-1]["atom_ids"] += ["100", "101"]
    exact = pro.component_sample(cards)
    assert exact["slots"] == 50 and all(
        b in [c["atom_ids"] for c in cards] for b in exact["blocks"]
    )


def test_synergy_denominators_include_all_selected_parts(graded_components):
    assert graded_components["component_coverage"] == {
        "parent_wholes": 1,
        "planned": 1,
        "not_sampled": 0,
        "complete": {"pair": 1},
        "missing": 0,
        "parts": 2,
        "order": "whole_then_parts_then_duel",
        "first_exposure": False,
    }


def test_held_whole_comparison_refits_without_both_labels():
    from tools.research_loop.combo_audit import _held_scores, leave_pair_out

    rows = []
    group = []
    for i in range(12):
        grade = ("great", "keep", "dull")[i % 3]
        c = card(i, [str(2 * i), str(2 * i + 1)])
        c["predictions"] = {
            "M_combo_prior_v1": {"utility_score": 0.5, "w1_score": i % 5}
        }
        group.append((c, grade))
        rows.append({"answer": grade, "generator": c["generator"], "w1_score": i % 5})
    for i in range(len(rows)):
        for j in range(i):
            changed = [
                dict(r, answer="drop" if k in (i, j) else r["answer"])
                for k, r in enumerate(rows)
            ]
            assert _held_scores(rows, i, j) == _held_scores(changed, i, j)
    summary = leave_pair_out(group)
    assert summary["comparisons"] == 16
    assert summary["prior_great_keep"] == 0.5
    assert leave_pair_out(group[:4])["status"] == "insufficient_support"
    with pytest.raises(ValueError, match="disjoint"):
        leave_pair_out(group + group[:1])


def feed_evidence(warehouse, tmp_path, duels):
    from tools.research_loop import discover_observation as observed

    spec = {
        "assignment_id": "label-drafts-experiment-5",
        "grader_id": "test-grader",
        "snapshot_id": "fixture",
        "window_seconds": 120,
        "request": {
            "surface": "web",
            "method": "GET",
            "path": "/api/feed",
            "context_sha256": sha256_json("unfiltered"),
            "query": {"limit": 20, "offset": 0, "event_pct": 0.15},
        },
    }
    reg = observed.register(warehouse, write(tmp_path / "spec", spec))
    stamps = datetime.now(UTC).isoformat()
    page = [{"fixture": i} for i in range(3)]
    members = [
        {"position": i + 1, "item_sha256": sha256_json(row), "exclusion": "game"}
        for i, row in enumerate(page)
    ]
    for i, c in enumerate(duels):
        side = c["discover_side"]
        members[2 * i].update(
            exclusion=None,
            display_sha256=sha256_json(c["display"][side]),
            atom_ids=c["atom_ids"] if side == "left" else c["right_atom_ids"],
        )
    return spec, {
        "source": "observed_live_response",
        "request": spec["request"],
        "status": 200,
        "registration_sha256": reg["registration_sha256"],
        "members": members,
        "requested_at": stamps,
        "received_at": stamps,
        "response": {"items": page, "edition": "test-edition"},
    }


def test_discover_original_order_receipt_context_and_window(warehouse, tmp_path):
    from copy import deepcopy
    from datetime import timedelta
    from tools.research_loop import discover_observation as observed

    duels = [card(1, ["1"], ["2"]), card(2, ["3"], ["4"])]
    for i, c in enumerate(duels):
        c.update(discover_side=("left", "right")[i], discover_position=1 + i * 2)
    spec, data = feed_evidence(warehouse, tmp_path, duels)

    def observe(obj):
        return observed.observe(warehouse, write(tmp_path / "feed", obj))

    for key, bad in (
        ("source", "replay"),
        ("request", {**spec["request"], "surface": "ios"}),
        ("registration_sha256", "wrong"),
        ("status", 403),
        ("members", data["members"][:-1]),
        ("requested_at", "2020-01-01T00:00:00+00:00"),
    ):
        with pytest.raises(ValueError):
            observe({**data, key: bad})
    changed = deepcopy(data)
    changed["response"]["items"].reverse()
    with pytest.raises(ValueError, match="order"):
        observe(changed)
    digest = observe(data)["observation_sha256"]
    changed = deepcopy(data)
    changed["response"]["edition"] = "new"
    with pytest.raises(ValueError, match="immutable"):
        observe(changed)
    with closing(init_warehouse(warehouse)) as conn:
        plan = make_plan(5, cards=duels, observation=digest)
        now = datetime.now(UTC)
        assert observed.verify(conn, plan, duels, now)["eligible"] == 2
        with pytest.raises(ValueError, match="stale"):
            observed.verify(conn, plan, duels, now + timedelta(seconds=121))
        with pytest.raises(ValueError, match="denominator"):
            observed.verify(conn, plan, duels[:1], now)
        with pytest.raises(ValueError, match="order"):
            observed.verify(conn, plan, duels[::-1], now)
        duels[1]["right_atom_ids"] = ["5"]
        with pytest.raises(ValueError, match="members"):
            observed.verify(conn, plan, duels, now)


def test_all_offer_roles_reject_unresolved_reserved_or_linked_members(warehouse):
    from tools.research_loop.exposure import offer_components

    with closing(init_warehouse(warehouse)) as conn, conn:
        conn.execute(
            "UPDATE market_atoms SET is_sealed_eval=1,cv_fold=NULL WHERE atom_id='99'"
        )
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='reserved alias' WHERE atom_id IN ('98','99')"
        )
        conn.execute("""INSERT INTO atom_semantics(atom_id,model_version,primary_entity)
                        VALUES ('99','fixture','Name One'), ('97','other','NAME-ONE')""")
        conn.execute(
            "UPDATE market_atoms SET external_id='venue-copy' WHERE atom_id IN ('96','99')"
        )
        conn.execute(
            "UPDATE market_atoms SET market_id=111 WHERE atom_id IN ('95','99')"
        )
        conn.execute(
            "INSERT INTO atom_semantics(atom_id,model_version,primary_entity) VALUES ('94','fixture','Reserved.Alias')"
        )
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='different' WHERE atom_id='94'"
        )
        conn.execute("UPDATE market_atoms SET cv_fold=NULL WHERE atom_id='93'")
        excluded, _ = offer_components(conn, "test-grader")
        assert excluded == set(map(str, range(93, 100)))
        assert pro.excluded_stories(conn) == excluded
        for n in [1, 2, 3, 4, 5, 2]:
            ids = [str(i) for i in range(n)]
            assert pro._marks(conn, "fixture", ids, excluded)
            for pos in range(n):
                for bad_id in ("unknown", *map(str, range(93, 100))):
                    with pytest.raises(ValueError, match="ineligible"):
                        pro._marks(
                            conn,
                            "fixture",
                            [*ids[:pos], bad_id, *ids[pos + 1 :]],
                            excluded,
                        )


def test_recheck_scores_before_display_and_on_replay():
    import random
    from tools.research_loop.stage_batches import _forecast_order

    cards = []
    for i in range(1, 51):
        c = card(i, [str(i), str(i + 50)])
        forecast = c["predictions"].pop("model")
        forecast["utility_score"] = (50 - i) / 50
        c["predictions"] = {"M_combo_prior_v1": forecast}
        cards.append(c)
    for seed in range(100):
        rng = random.Random(seed)
        rng.shuffle(cards)
        pro._check_model_ranks(cards, 2)
    for i, c in enumerate(cards, 1):
        c["predictions"]["M_combo_prior_v1"]["rank_in_universe"] = i
    with pytest.raises(ValueError, match="original score order"):
        pro._check_model_ranks(cards, 2)
    rows = [{"atom_id": str(i), "utility_score": i} for i in range(50)]
    assert _forecast_order(rows) == rows[::-1]
    with pytest.raises(ValueError, match="duplicate"):
        _forecast_order([*rows, rows[-1]])


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("change", ["missing", "stale", "meta", "duplicate", "reveal"])
def test_both_duel_faces_require_reader_rows(warehouse, side, change):
    from tools.research_loop.card_faces import check_frozen_faces

    duel = card(1, ["2"], ["3"])
    duel["discover_side"] = "right"
    with closing(init_warehouse(warehouse)) as conn:
        # Keep the live quote when it differs from the archived challenger.
        observed = duel["display"]["right"]["face"]["preview_rows"]
        observed[0]["percent"], observed[1]["percent"] = 60, 40
        check_frozen_faces(conn, [duel], set(), 5)
        shown = duel["display"][side]
        face = shown["face"]
        if change == "missing":
            del shown["face"]
        elif change == "stale":
            face["prompt_text"] = "A different question?"
        elif change == "meta":
            face["sub_text"] = "1. Yes 2. No"
        elif change == "duplicate":
            face["preview_rows"][1]["label"] = "YES!"
        else:
            face["footer_note"] = "At the reveal: A later outcome."
        with pytest.raises(ValueError):
            check_frozen_faces(conn, [duel], set(), 5)


def test_control_anchors_need_volume_without_changing_grade_predictions():
    import random
    from types import SimpleNamespace

    from tools.research_loop.stage_batches import _select_batch_2_combos

    atoms = [
        {"atom_id": str(i), "p_market": 0.4, "volume_24h": None if i < 16 else 10}
        for i in range(40)
    ]
    candidates = [
        SimpleNamespace(
            combo_id=str(i),
            atom_ids=(str(i), str(i + 1)),
            generator="G5a_contested_yardstick",
            score=100 - i,
        )
        for i in range(0, 28, 2)
    ]
    controls = [
        SimpleNamespace(
            combo_id=str(i),
            atom_ids=(str(i), str(i + 1)),
            generator="matched_random_control",
            score=0,
        )
        for i in range(28, 40, 2)
    ]
    selected = _select_batch_2_combos(
        candidates, controls, atoms, random.Random(472), require_verified=True
    )
    assert len(selected) == 14
    assert len({row["match"]["anchor"] for row in selected if row["match"]}) == 6
    assert [row["candidate"].combo_id for row in selected[6:8]] == ["0", "2"]
    assert [c.score for c in candidates] == list(range(100, 72, -2))


def test_ordered_first_displays_must_follow_handoff_and_precede_grading():
    from itertools import combinations

    now = datetime.now(UTC)

    def at(step):
        return (now + timedelta(seconds=step)).isoformat()

    cards = [card(i, [str(i)], [str(i + 20)]) for i in range(1, 21)]
    study = {"batch": 5, "cards": cards}
    checked = {"checked_at": at(0)}
    original = {
        c["card_id"]: {"offered_at": at(i), "graded_at": at(50 + i)}
        for i, c in enumerate(cards, 1)
    }
    assert len(pro._chronology(study, original, checked)) == 20
    for a, b in combinations(original, 2):
        with pytest.raises(ValueError, match="order"):
            pro._chronology(
                study, {**original, a: original[b], b: original[a]}, checked
            )
    with pytest.raises(ValueError, match="handoff"):
        pro._chronology(
            study, {**original, "1": dict(original["1"], offered_at=at(-1))}, checked
        )
    simultaneous = {k: dict(v, offered_at=at(1)) for k, v in original.items()}
    with pytest.raises(ValueError, match="order"):
        pro._chronology(study, simultaneous, checked)
    for k, row in simultaneous.items():
        row["first_display_at"] = original[k]["offered_at"]
    assert len(pro._chronology(study, simultaneous, checked)) == 20
    study.update(
        batch=3, cards=[card(1, ["1"]), card(2, ["2"]), card(3, ["1", "2"], ["1"])]
    )
    with pytest.raises(ValueError, match="before duels"):
        pro._chronology(study, {k: original[k] for k in ("1", "2", "3")}, checked)


def test_discover_duel_ignores_hidden_metadata_and_requires_source_wording(warehouse):
    from copy import deepcopy

    duel = card(1, ["1"], ["2"])
    duel["discover_side"] = "right"
    plan = make_plan(5, cards=[duel])
    with closing(init_warehouse(warehouse)) as conn:
        attack = deepcopy(duel)
        attack["display"]["right"] = dict(attack["display"]["left"], context_line="")
        with pytest.raises(ValueError, match="identical visible"):
            pro._design(conn, warehouse, plan, [attack], 5)
        challenger = duel["display"]["left"]
        challenger["prompt"] = "Unrelated?"
        _face(challenger)
        with pytest.raises(ValueError, match="frozen card"):
            pro._design(conn, warehouse, plan, [duel], 5)
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='ent_same_person' WHERE atom_id='1'"
        )
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='Same Person' WHERE atom_id='2'"
        )
        with pytest.raises(ValueError, match="overlapping"):
            pro._design(conn, warehouse, plan, [duel], 5)


def test_sampled_ordinary_controls_have_their_own_denominator(monkeypatch):
    parent = {
        "component_sample": {"blocks": [["1", "2"], ["3", "4"]]},
        "cards": [
            card(1, ["1", "2"]),
            {**card(2, ["3", "4"]), "acquisition_arm": "matched_random_control"},
        ],
    }
    monkeypatch.setattr(pro, "_get", lambda *_: parent)
    monkeypatch.setattr(
        pro,
        "_check_result",
        lambda *_: [
            {"atom_ids_json": json.dumps(["1", "2"]), "canonical_grade": "great"},
            {"atom_ids_json": json.dumps(["3", "4"]), "canonical_grade": "keep"},
        ],
    )
    answers = [(card(i, [str(i)]), "dull") for i in range(1, 5)]
    answers += [
        (card(5, ["1", "2"], ["1"]), "left"),
        (card(6, ["3"], ["3", "4"]), "left"),
    ]
    report = pro._report(None, 3, answers)
    assert report["whole_vs_part"]["votes"] == {"challenger": 1}
    assert report["whole_given_ordinary_parts"] == {"pair": {"great": 1}}
    by_size = report["ordinary_parts_by_option_count"]["2"]
    assert by_size["model"]["counts"]["great"] == 1
    assert by_size["controls"]["counts"]["keep"] == 1
    assert by_size["model"]["n"] == by_size["controls"]["n"] == 1
    assert report["sampled_controls"] == {
        "n": 1,
        "votes": {"part": 1},
        "whole_given_ordinary_parts": {"pair": {"keep": 1}},
    }


@pytest.mark.parametrize("side", ["left", "right"])
def test_multi_challenger_requires_ordered_verified_question(monkeypatch, side):
    from tools.research_loop import combo_verification as cv

    shown = {"prompt": "Fixture?", "member_titles": ["A", "B"]}
    challenger = "right" if side == "left" else "left"
    duel = {
        "discover_side": side,
        "acquisition_arm": "G2",
        "generator": "G2_persona_crossroads",
        "atom_ids" if side == "right" else "right_atom_ids": ["a", "b"],
        "display": {challenger: shown},
    }
    key = ("G2_persona_crossroads:test", ("a", "b"))
    digest = sha256_json(shown)
    monkeypatch.setattr(cv, "verified_display_sha", lambda _: {key: digest})
    for verdict in ("verified", "coincidence"):
        monkeypatch.setattr(cv, "verified_bindings", lambda _, v=verdict: {key: v})
        pro._check_challenger_combos(None, [duel])
    shown["prompt"] = "Other?"
    with pytest.raises(ValueError, match="unverified challenger"):
        pro._check_challenger_combos(None, [duel])
    shown["prompt"] = "Fixture?"
    monkeypatch.setattr(cv, "verified_bindings", lambda _: {key: "control"})
    with pytest.raises(ValueError, match="unverified challenger"):
        pro._check_challenger_combos(None, [duel])


@pytest.mark.parametrize("side", ["left", "right"])
def test_neither_controls_nor_unknown_methods_count_as_challengers(side):
    duel = card(1, ["1"], ["2"])
    duel.update(
        discover_side=side, generator="E1_SingleStack", acquisition_arm="exploit_e1"
    )
    pro._check_challenger_combos(None, [duel])
    for field in ("generator", "acquisition_arm"):
        for value in ("matched_random_control", "reference", "unknown"):
            with pytest.raises(ValueError, match="challenger arm"):
                pro._check_challenger_combos(None, [{**duel, field: value}])


def test_factorial_requires_independent_visible_treatments(
    warehouse, graded_components
):
    from copy import deepcopy

    cards = []
    for block in range(6):
        members = [str(30 + 3 * block + i) for i in range(3)]
        for style in ("a", "b"):
            for level in ("easy", "hard"):
                for size in (2, 3):
                    row = card(len(cards) + 1, members[:size])
                    row.update(
                        shown_wording_style=style,
                        difficulty=level,
                        block_id=f"block-{block}",
                    )
                    row["display"]["prompt"] = f"item {style} {level} {size}"
                    _face(row["display"])
                    cards.append(row)
    with closing(init_warehouse(warehouse)) as conn:

        def design(rows):
            pro._design(conn, warehouse, make_plan(4, cards=rows), rows, 4)

        with pytest.raises(ValueError, match="unbalanced factorial positions"):
            design(cards)
        for start in range(8, len(cards), 16):
            cards[start:start+8] = reversed(cards[start:start+8])
        for pos, row in enumerate(cards, 1):
            row["position"] = pos
        design(cards)
        interleaved = []
        for start in range(0, len(cards), 16):
            for a, b in zip(
                cards[start : start + 8], cards[start + 8 : start + 16], strict=True
            ):
                interleaved.extend(
                    sorted([a, b], key=lambda r: r["shown_wording_style"])
                )
        interleaved = [dict(r, position=i) for i, r in enumerate(interleaved, 1)]
        with pytest.raises(ValueError, match="unbalanced factorial positions"):
            design(interleaved)
        hidden = deepcopy(cards)
        for row in hidden:
            d = row["display"]
            d["context_line"] = d["prompt"]
            d["prompt"] = "Same visible prompt"
            _face(d)
        with pytest.raises(ValueError, match="identical factorial"):
            design(hidden)
        swapped = deepcopy(cards)
        for row in swapped:
            row["display"]["member_titles"].reverse()
            _face(row["display"])
        with pytest.raises(ValueError, match="unordered factorial"):
            design(swapped)
        recycled = deepcopy(cards)
        for i, row in enumerate(recycled):
            row["atom_ids"] = cards[i % 8]["atom_ids"]
            row["display"] = dict(cards[i % 8]["display"], context_line=str(i))
        with pytest.raises(ValueError, match="related factorial"):
            design(recycled)
        conn.execute(
            "UPDATE market_atoms SET alias_subject_id='same' WHERE atom_id IN ('30','33')"
        )
        with pytest.raises(ValueError, match="related factorial"):
            design(cards)


def test_generator_yield_uses_exact_anchor_and_ignores_display_order():
    a = dict(card(1, ["1", "2"]), generator="G5a_contested_yardstick")
    b = dict(card(2, ["3", "4"]), generator="G5b_longshot_yardstick")
    unmatched = dict(a, target_key="third")
    larger = dict(b, atom_ids=["5", "6", "7"], target_key="fourth")

    def control(anchor):
        return dict(generator="matched_random_control", match={"anchor": anchor})

    rows = [
        (control("key2"), "great"),
        (a, "great"),
        (b, "dull"),
        (unmatched, "keep"),
        (larger, "drop"),
        (control("key1"), "fix"),
    ]
    groups = pro._generator_yield(rows)
    assert groups == pro._generator_yield(rows[::-1])
    group = groups["2"]["G5a"]
    assert group["model"]["n"] == 2 and group["model"]["counts"]["keep"] == 1
    assert group["matched_anchors"]["n"] == 1
    assert group["matched_anchors"]["counts"]["great"] == 1
    assert group["controls"]["counts"]["fix"] == 1
    assert groups["2"]["G5b"]["controls"]["counts"]["great"] == 1
    assert groups["2"]["G5b"]["matched_anchors"]["counts"]["dull"] == 1
    assert groups["3"]["G5b"]["model"]["counts"]["drop"] == 1
    assert set(groups["3"]["G5b"]) == {"model"}


def test_control_success_cannot_improve_structured_ranking_or_coverage():
    first = card(1, ["1", "2"])
    second = card(2, ["3", "4"])
    third = card(3, ["5", "6", "7"])
    control = {
        **card(4, ["8", "9"]),
        "acquisition_arm": "matched_random_control",
        "generator": "matched_random_control",
        "match": {"anchor": "key1", "method": "prob"},
    }
    for c, utility, probability in (
        (first, 0.5, 0.9),
        (second, 0.5, 0.1),
        (control, 0.1, 0.05),
    ):
        c["predictions"]["model"].update(utility_score=utility, p_great=probability)
    original = [(first, "great"), (second, "keep"), (third, "dull")]
    before = pro._report(None, 2, original)
    after = pro._report(None, 2, [*original, (control, "dull")])
    assert after["by_shape_includes_controls"]
    assert after["structured_by_shape"] == before["structured_by_shape"]
    pairs = after["structured_by_shape"]["pair"]
    whole = after["by_shape"]["pair"]
    assert pairs["coverage"]["great_rest_comparisons"] == 1
    assert whole["coverage"]["great_rest_comparisons"] == 2
    assert pairs["models"]["model"]["great_rest_utility_auc"] == 0.5
    assert whole["models"]["model"]["great_rest_utility_auc"] == 0.75
    assert pairs["models"]["model"]["great_keep_auc"] == 0.5
    assert pairs["models"]["model"]["great_rest_probability_auc"] == 1
    assert pairs["models"]["model"]["accuracy"] == 0.5
    assert after["matched_pairs"]["n"] == 1
    by_size = after["whole_by_option_count"]
    assert after["selected_by_size_and_generator"]["2"]["G2"] == by_size["2"]
    assert by_size["2"]["model"]["n"] == 2
    assert by_size["2"]["matched_anchors"]["n"] == by_size["2"]["controls"]["n"] == 1
    assert by_size["2"]["matched_anchors"]["counts"]["great"] == 1
    assert by_size["2"]["controls"]["counts"]["dull"] == 1
    assert by_size["3"]["model"]["n"] == 1
    assert "controls" not in by_size["3"]
    assert after["structured_by_shape"]["set"]["n"] == 1
    assert (
        after["structured_by_shape"]["set"]["models"]["model"]["great_rest_utility_auc"]
        is None
    )

    del second["predictions"]["model"]["p_great"]
    control["predictions"] = {}
    partial = pro._report(None, 2, [*original, (control, "keep")])
    assert partial["by_shape"]["pair"]["models"] == {}
    result = partial["structured_by_shape"]["pair"]["models"]["model"]
    assert result["great_rest_probability_auc"] is None
    assert result["great_rest_utility_auc"] == 0.5


def test_balanced_totals_do_not_prove_balanced_duel_order():
    cards = [
        dict(position=i, discover_side="right" if i <= 10 else "left")
        for i in range(1, 21)
    ]
    assert not pro._position_balance(cards, 5)
    for i, c in enumerate(cards):
        c["discover_side"] = "right" if i % 2 else "left"
    assert pro._position_balance(cards[::-1], 5)


def test_pre_offer_member_effect_is_separate_and_bound(warehouse, monkeypatch):
    from tools.research_loop.combo_audit import bind_member_test, member_test_report
    from copy import deepcopy

    entries = []
    forecasts = {}
    blind = []
    for i in range(24):
        ids = [f"{i}-{j}" for j in range(3 if i == 23 else 2)]
        forecasts.update({k: (1, {"p_great": i / 24}) for k in ids})
        entries.append(
            dict(
                combo_id=f"q{i}",
                atom_ids=ids,
                score=i / 50,
                w1_score=3,
                synergy_score=1 - i / 100,
                acquisition_arm="G1",
                generator="G1_parallel_family",
                sampling_propensity=1.0,
            )
        )
        blind.append(dict(card_id=str(i), position=i + 1, prompt="Fixture"))
    del forecasts["21-0"]
    entries[22].update(
        generator="matched_random_control", match={"anchor": "q0", "method": "fam"}
    )
    original_blind = deepcopy(blind)
    bind_member_test(entries, forecasts)
    assert "member_test_v1" not in entries[21] and "member_test_v1" not in entries[22]
    assert entries[23]["member_test_v1"]["whole"]["rank"] == 1
    assert entries[0]["member_test_v1"]["whole"]["rank"] == 1
    assert entries[20]["member_test_v1"]["with_e1"]["rank"] == 1
    group = [
        (dict(target_key=e["combo_id"], **e), "great" if i == 0 else "keep")
        for i, e in enumerate(entries[:22])
    ]
    scores = member_test_report(group[::-1])
    assert (scores["covered"], scores["unscored"]) == (21, 1)
    assert scores["whole"]["precision_at_20"] == 0.05
    assert scores["with_e1"]["precision_at_20"] == 0
    assert scores["whole"]["great_keep_auc"] == 1.0
    assert scores["with_e1"]["great_keep_auc"] == 0
    assert scores["whole"]["judged_order"]["great_mean_midrank"] == 1
    assert scores["with_e1"]["judged_order"]["great_mean_midrank"] == 21
    assert scores["whole"]["judged_order"]["cutoffs"]["5"]["counts"] == {
        "great": 1,
        "keep": 4,
    }
    monkeypatch.setattr(
        pro, "_forecasts", lambda *args: {e["combo_id"]: {"model": {}} for e in entries}
    )
    with closing(init_warehouse(warehouse)) as conn, conn:
        digest = pro.record_proposal(conn, "trial", entries, blind, "t")
        locked = pro._get(conn, "proposal:trial")
        assert sha256_json(locked) == digest
        assert locked[0]["member_test_v1"] == entries[0]["member_test_v1"]
        assert all("member_test_v1" not in c["display"] for c in locked)
        changed = deepcopy(entries)
        changed[0]["member_test_v1"]["whole"]["score"] = 0.1
        with pytest.raises(ValueError, match="immutable"):
            pro.record_proposal(conn, "trial", changed, blind, "t")
        assert pro._get(conn, "proposal:trial") == locked
    assert blind == original_blind
    group[1][0]["member_test_v1"]["whole"]["rank"] = 1
    with pytest.raises(ValueError, match="precommitted"):
        member_test_report(group)


def test_ranked_yield_counts_and_tie_bounds_are_judged_pool_only():
    from itertools import permutations
    from tools.research_loop.eval_harness import judged_prefixes

    prefix = [("dull", 1), ("great", 0.9), ("keep", 0.8)]
    tied = [("great", 0.6), ("keep", 0.6), ("great", 0.6), ("fix", 0.6)]
    achieved = []
    for order in permutations(tied):
        stats = judged_prefixes([*prefix, *order])
        assert stats["great_mean_midrank"] == pytest.approx((2 + 5.5 * 2) / 3)
        assert set(stats["cutoffs"]) == {"5"}
        cut = stats["cutoffs"]["5"]
        assert cut["great_cutoff_range"] == [1, 3]
        assert cut["great_pool_ceiling"] == 3
        assert cut["great_reorder_headroom"] == 3 - cut["counts"]["great"]
        achieved.append(cut["counts"]["great"])
        assert cut["great_recall"] == achieved[-1] / 3
        assert cut["great_precision"] == achieved[-1] / 5
    assert set(achieved) == {1, 2, 3}
    no_great = judged_prefixes([("keep", 0.2)] * 10)
    assert no_great["great_mean_midrank"] is None
    assert no_great["cutoffs"]["10"]["great_recall"] is None
    assert no_great["cutoffs"]["10"]["great_pool_ceiling"] == 0
    assert no_great["cutoffs"]["10"]["great_reorder_headroom"] == 0
    all_great = judged_prefixes([("great", 1)] * 7)
    assert all_great["great_mean_midrank"] == 4
    assert all_great["cutoffs"]["5"]["great_pool_ceiling"] == 5
    assert all_great["cutoffs"]["5"]["great_reorder_headroom"] == 0


@pytest.mark.parametrize("grader", ["unknown", "grader:unknown", "fixture-a"])
def test_uncertain_exposure_blocks_every_grader_without_assigning_a_vote(
    warehouse, grader
):
    from tools.research_loop.exposure import offer_components
    from tools.research_loop.reconcile import reconcile_all_grades

    p = warehouse.parent / "previous.json"
    write(
        p,
        {
            "grades": [
                dict(
                    slate_id="trial",
                    position=i + 1,
                    surface="discover",
                    grader=grader,
                    grade="interesting",
                    item_key=f"fun:toy:{i}",
                )
                for i in range(50)
            ]
        },
    )
    reconcile_all_grades(
        warehouse, warehouse.parent / "none", sources_config={"ranking_grades": p}
    )
    with closing(init_warehouse(warehouse)) as db:
        assert db.execute("SELECT COUNT(*) FROM unified_judgments").fetchone()[0] == 50
        seen = set(map(str, range(50)))
        assert seen <= offer_components(db, "fixture-a")[0]
        assert (seen <= offer_components(db, "fixture-b")[0]) == (grader != "fixture-a")


def _member_panel(delta=0, *, previous=None, legs=2):
    from tools.research_loop.combo_audit import bind_member_test

    entries, e1 = [], {}
    values = (
        [(0.99, 0.95)] * 19
        + [(0.69617, 0.49 + delta), (0.70117, 0.48)]
        + [(0.2, 0.1)] * 19
    )
    for i, (synergy, probability) in enumerate(values):
        members = [f"leg-{i}-{k}" for k in range(legs)]
        entries.append(
            dict(
                combo_id=f"q{i:02}",
                target_key=f"q{i:02}",
                atom_ids=members,
                score=0.9 - i / 100,
                generator="G6_llm_scout",
                w1_score=5,
                synergy_score=synergy,
            )
        )
        for k in members:
            e1[k] = (1, {"p_great": probability})
    bind_member_test(entries, e1, previous=previous)
    return [(e, "great" if i == 19 else "keep") for i, e in enumerate(entries)]


@pytest.mark.parametrize("legs", [2, 3, 4])
@pytest.mark.parametrize(
    "delta,bounds", [(0, [0, 1]), (0.001, [1, 1]), (-0.001, [0, 0])]
)
def test_member_decimal_tie_at_rank_twenty(legs, delta, bounds):
    from tools.research_loop.combo_audit import member_test_report

    panel = _member_panel(delta, legs=legs)
    frozen = [c for c, _ in panel]
    digest = sha256_json(frozen)
    assert _member_panel(delta, previous=frozen, legs=legs) == panel
    assert sha256_json(frozen) == digest
    report = member_test_report(panel[::-1])
    assert report["score_policy"] == "decimal12_half_even"
    row = next(
        r
        for r in report["paired_yield"]["comparisons"]
        if r["baseline"] == "whole"
        and r["challenger"] == "with_e1"
        and r["slots"] == 20
    )
    assert row["score_ties"]["net_bounds"]["great"] == bounds
    metric = report["with_e1"]
    assert metric["tied_cutoff"] == (delta == 0)
    assert metric["top20_great_range"] == bounds
    assert metric["judged_order"]["cutoffs"]["20"]["great_cutoff_range"] == bounds
    assert metric["great_keep_auc"] == pytest.approx((19 + sum(bounds) / 2) / 39)
    assert report["whole_vs_with_e1"]["whole_minus_with_e1_bounds"] == [
        -bounds[1],
        -bounds[0],
    ]
    if not delta:
        for c in frozen[19:21]:
            assert c["member_test_v1"]["with_e1"]["score"] == 0.776468


def test_member_precision_is_bound_before_display_and_preserves_legacy_replay():
    from tools.research_loop.combo_audit import member_test_report

    assert all("member_test_v1" not in c for c, _ in _member_panel(previous=[{}]))
    legacy = _member_panel(previous=[{"member_test_v1": {}}])
    assert all("score_policy" not in c["member_test_v1"] for c, _ in legacy)
    assert legacy[20][0]["member_test_v1"]["with_e1"]["score"] == 0.7764679999999999
    assert member_test_report(legacy)["score_policy"] == "legacy_float"
    assert _member_panel(previous=[c for c, _ in legacy]) == legacy
    mixed = legacy[:1] + _member_panel()[1:]
    with pytest.raises(ValueError, match="policy"):
        member_test_report(mixed)
    with pytest.raises(ValueError, match="policy"):
        _member_panel(previous=[c for c, _ in mixed])


def test_whole_counts_by_exact_size_and_independent_component_grades(monkeypatch):
    cards = [
        card(i, [f"{i}-{j}" for j in range(n)])
        for i, n in enumerate([2, 2, 3, 4, 5], 1)
    ]
    answers = list(zip(cards, ["keep", "great", "great", "fix", "dull"], strict=True))
    whole = pro._report(None, 2, answers)["whole_by_option_count"]
    assert {k: v["model"]["n"] for k, v in whole.items()} == {
        "2": 2,
        "3": 1,
        "4": 1,
        "5": 1,
    }
    assert whole["3"]["model"]["counts"]["great"] == 1
    assert whole["4"]["model"]["counts"]["fix"] == 1
    assert whole["5"]["model"]["counts"]["dull"] == 1
    assert all("controls" not in v for v in whole.values())
    parent = {
        "cards": cards,
        "component_sample": {"blocks": [c["atom_ids"] for c in cards]},
    }
    monkeypatch.setattr(pro, "_get", lambda *_: parent)
    monkeypatch.setattr(
        pro,
        "_check_result",
        lambda *_: [
            {"atom_ids_json": json.dumps(c["atom_ids"]), "canonical_grade": g}
            for c, g in answers
        ],
    )
    components = [aid for c in cards for aid in c["atom_ids"]]
    grades = [
        (card(i, [a]), "great" if a == "2-0" else "keep" if i % 2 else "dull")
        for i, a in enumerate(components, 1)
    ]
    report = pro._report(None, 3, grades)
    independent = report["ordinary_parts_by_option_count"]
    assert independent["2"]["model"]["n"] == 1
    assert independent["2"]["model"]["counts"]["great"] == 0
    assert independent["3"]["model"]["counts"]["great"] == 1
    assert independent["4"]["model"]["counts"]["fix"] == 1
    assert not report["component_coverage"]["first_exposure"]


def test_exact_grade_errors_do_not_reward_an_easy_control_or_infer_grade_from_rank():
    rows = []
    for i, (actual, call) in enumerate(
        [
            ("great", "keep"),
            ("great", "great"),
            ("keep", "great"),
            ("dull", "great"),
            ("dull", "keep"),
            ("fix", "drop"),
            ("drop", "drop"),
        ],
        1,
    ):
        c = card(i, [f"a{i}", f"b{i}"])
        c["predictions"]["model"]["predicted_grade"] = call
        rows.append((c, actual))
    control = card(8, ["a8", "b8"])
    control.update(
        acquisition_arm="matched_random_control", generator="matched_random_control"
    )
    control["predictions"]["model"]["predicted_grade"] = "dull"
    report = pro._report(None, 2, [*rows, (control, "dull")])
    model = report["structured_by_shape"]["pair"]["models"]["model"]
    result = model["exact_grade"]
    assert (result["n"], result["correct"]) == (7, 2)
    assert model["accuracy"] == 2 / 7
    assert model["great_call_precision"] == 1 / 3
    assert model["great_call_recall"] == 1 / 2
    matrix = result["actual_by_predicted"]
    assert matrix["great"]["keep"] == matrix["dull"]["great"] == 1
    assert matrix["fix"]["drop"] == matrix["drop"]["drop"] == 1
    assert result["vs_constant_grade"]["dull"] == {
        "constant_correct": 2,
        "both_correct": 0,
        "model_only_correct": 2,
        "constant_only_correct": 2,
        "net_correct": 0,
    }
    assert result["vs_constant_grade"]["great"]["both_correct"] == 1
    pooled = report["by_shape"]["pair"]["models"]["model"]["exact_grade"]
    assert (pooled["n"], pooled["correct"]) == (8, 3)
    assert pooled["vs_constant_grade"]["dull"]["both_correct"] == 1


def test_exact_grade_comparison_requires_complete_ordinal_predictions():
    with pytest.raises(ValueError, match="incomplete forecast"):
        pro._forecast_errors({"a": "great"}, {"b": "great"})
    with pytest.raises(ValueError, match="ordinal grades"):
        pro._forecast_errors({"a": "keep"}, {"a": "both"})
    absent = pro._forecast_errors({"a": "dull"}, {"a": "keep"})
    assert absent["vs_constant_grade"]["great"]["constant_correct"] == 0
    assert absent["actual_by_predicted"]["great"] == dict.fromkeys(pro.GRADES, 0)


def test_no_great_parts_uses_all_fully_judged_wholes(monkeypatch):
    cards = [
        card(i, [f"{i}-{j}" for j in range(n)])
        for i, n in enumerate([2, 2, 2, 2, 3, 4, 5], 1)
    ]
    cards[3]["generator"] = "matched_random_control"
    parent = {
        "cards": cards,
        "component_sample": {"blocks": [c["atom_ids"] for c in cards[:-1]]},
    }
    outcomes = [
        {"atom_ids_json": json.dumps(c["atom_ids"]), "canonical_grade": g}
        for c, g in zip(
            cards,
            ["great", "keep", "great", "great", "dull", "great", "great"],
            strict=True,
        )
    ]
    monkeypatch.setattr(pro, "_get", lambda *_: parent)
    monkeypatch.setattr(pro, "_check_result", lambda *_: outcomes)
    parts = [
        ["fix", "dull"],
        ["great", "dull"],
        ["keep", "dull"],
        ["drop", "dull"],
        ["keep", "keep", "drop"],
        ["dull"] * 3 + ["great"],
    ]
    rows = [
        (card(i, [aid]), grade)
        for i, (aid, grade) in enumerate(
            (
                (a, g)
                for c, gs in zip(cards[:-1], parts, strict=True)
                for a, g in zip(c["atom_ids"], gs, strict=True)
            ),
            1,
        )
    ]
    first = pro._report(None, 3, rows)
    outcomes[0]["canonical_grade"], outcomes[1]["canonical_grade"] = "keep", "great"
    second = pro._report(None, 3, rows[::-1])
    assert (
        first["ordinary_parts_by_option_count"]
        == second["ordinary_parts_by_option_count"]
    )
    for report, expected in [(first, 2), (second, 1)]:
        cells = report["component_yield_by_option_count"]
        assert set(cells) == {"2", "3", "4"}
        model, control = cells["2"]["model"], cells["2"]["controls"]
        assert model["n"] == 3 and model["counts"]["great"] == 2
        assert model["no_great_part"]["n"] == 2
        assert model["no_great_part"]["counts"]["great"] == expected
        assert model["no_great_part"]["counts"]["keep"] == 2 - expected
        assert (
            model["great_without_great_part_per_100_fully_judged"] == 100 * expected / 3
        )
        assert model["great_per_100_ordinary_opportunities"] == 100
        assert control["great_without_great_part_per_100_fully_judged"] == 100
        assert control["great_per_100_ordinary_opportunities"] is None
        assert cells["3"]["model"]["no_great_part"]["counts"]["dull"] == 1
        assert cells["4"]["model"]["no_great_part"]["n"] == 0
        assert cells["4"]["model"]["great_without_great_part_per_100_fully_judged"] == 0
        assert report["component_coverage"]["not_sampled"] == 1
    with pytest.raises(ValueError, match="incomplete part"):
        pro._report(None, 3, rows[1:])
    with pytest.raises(ValueError, match="duplicate part"):
        pro._report(None, 3, [*rows, (card(90, rows[0][0]["atom_ids"]), "dull")])
    outcomes[1] = outcomes[0]
    with pytest.raises(ValueError, match="duplicate whole"):
        pro._report(None, 3, rows)


@pytest.mark.parametrize("width", [1, 2, 3])
def test_probability_coverage_never_imputes_unscored_controls(width):
    rows = []
    for i, (grade, p) in enumerate(
        [
            ("great", 0.75),
            ("keep", 0.25),
            ("dull", 0),
            ("great", None),
            ("fix", 0.25),
            ("drop", 0),
        ]
    ):
        c = card(i + 1, [f"{i}-{j}" for j in range(width)])
        if i in (2, 3):
            c["acquisition_arm"] = (
                "random_control" if width == 1 else "matched_random_control"
            )
        pred = c["predictions"]["model"]
        pred.update(p_great=p, p_playable=p)
        if i != 1:
            c["predictions"]["other"] = dict(pred, p_great=0.5)
        rows.append((c, grade))
    result = pro._measure(rows)
    assert result["models"]["model"]["great_brier"] is None
    assert result["models"]["model"]["great_rest_probability_auc"] is None
    assert "other" not in result["models"]
    coverage = result["coverage"]["probabilities"]
    assert coverage == pro._measure(rows[::-1])["coverage"]["probabilities"]
    great = coverage["p_great"]
    assert great["positive_grades"] == ["great"] and great["fill_rule"] == "none"
    arms = great["by_model"]["model"]
    assert arms["all"]["n"] == 6 and arms["all"]["predicted"] == 5
    assert arms["controls"]["missing"] == arms["controls"]["missing_positives"] == 1
    assert arms["controls"]["scored_only"]["brier"] == 0
    assert arms["controls"]["scored_only"]["auc"] is None
    assert arms["all"]["scored_only"]["auc"] == 1
    assert arms["all"]["scored_only"]["brier"] == 3 / 80
    assert arms["non_controls"]["scored_only"]["squared_error_sum"] == 3 / 16
    for m in ("other", "model"):
        common = great["by_model"][m]["common_scored"]
        assert common["predicted"] == common["n"] == 4
        assert common["positives"] == 1
    playable = coverage["p_playable"]
    assert playable["excluded"] == 2
    assert playable["positive_grades"] == ["great", "keep"]
    assert playable["by_model"]["model"]["all"]["scored_only"]["n"] == 3
    assert playable["by_model"]["model"]["all"]["scored_only"]["brier"] == 10 / 48
    rows[3][0]["predictions"]["model"]["p_great"] = 0
    complete = pro._measure(rows)
    assert complete["models"]["model"]["great_brier"] == 19 / 96
    assert (
        complete["coverage"]["probabilities"]["p_great"]["by_model"]["model"][
            "controls"
        ]["scored_only"]["auc"]
        == 0.5
    )


@pytest.mark.parametrize("field", ["p_great", "p_playable", "p_great_given_playable"])
def test_only_real_probabilities_before_conversion(field):
    from tools.research_loop.stage_batches import _forecast_order

    row = dict(atom_id="test", utility_score=0.5)
    for bad in (True, False, "0.625", -0.1, 1.1, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="probability"):
            _forecast_order([{**row, field: bad}])
    for p in (None, 0, 1, 0.625):
        given = [{**row, field: p}]
        assert _forecast_order(given) == given


def test_b2_only_predicts_great_even_when_legacy_columns_were_populated():
    from copy import deepcopy
    from tools.research_loop.eval_harness import _validate_scores
    from tools.research_loop.single_engine import B2_FunRank_Hashed, MarketItem

    b2, e1 = "B2_FunRank_Hashed", "E1_SingleStack"
    items = [MarketItem(str(i), f"Title {i}", f"Title {i}") for i in range(4)]
    preds = B2_FunRank_Hashed().predict(items)
    _validate_scores(items, preds)
    assert all(p.p_great == p.utility_score for p in preds)
    assert all(p.p_playable is p.p_great_given_playable is None for p in preds)
    preds[0].p_playable = preds[0].p_great
    with pytest.raises(ValueError, match="probability"):
        _validate_scores(items, preds)

    rows = []
    for i, g in enumerate(("great", "keep", "dull", "fix", "drop")):
        c = card(i + 1, [str(i)])
        pred = c["predictions"].pop("model")
        pred.update(p_great=0.5, p_playable=0.5)
        c["predictions"] = {b2: dict(pred), e1: dict(pred)}
        rows.append((c, g))
    before = deepcopy(rows)
    targets = pro._measure(rows)["coverage"]["probabilities"]
    assert rows == before
    assert targets["p_great"]["by_model"][b2]["all"]["predicted"] == 5
    play = targets["p_playable"]
    assert play["origins"][b2] == "unsupported_great_only"
    assert play["origins"][e1] == "playable_head"
    assert play["ignored_stored_values"][b2] == 3
    assert play["common_models"] == [e1]
    absent = play["by_model"][b2]["all"]
    assert absent["predicted"] == 0 and absent["missing"] == 3
    assert absent["scored_only"]["auc"] is absent["scored_only"]["brier"] is None
    assert play["by_model"][e1]["common_scored"]["predicted"] == 3


def test_discover_numeric_output_cannot_establish_source_coverage():
    from tools.research_loop.single_engine import B1_Discover_Incumbent, MarketItem

    model = B1_Discover_Incumbent()
    examples = [
        (None, None),
        (0, None),
        (60, " BLOCKED "),
        (60, None),
        (None, "suppressed"),
        (-1, "excluded"),
        (0, "dropped"),
    ]
    items = [
        MarketItem(
            str(i),
            "Item",
            "Item",
            discover_incumbent_score=source,
            discover_quality_class=quality,
        )
        for i, (source, quality) in enumerate(examples)
    ]
    forecasts = model.predict(items)
    assert [p.p_playable for p in forecasts] == [0, 0, 0, 0.6, 0, 0, 0]
    assert [p.p_great for p in forecasts] == [0, 0, 0, 0.36, 0, 0, 0]
    rows = []
    for i, p in enumerate(forecasts):
        c = card(i + 1, [str(i)])
        c["predictions"][model.model_id] = dict(
            c["predictions"].pop("model"), p_playable=p.p_playable, p_great=p.p_great
        )
        rows.append((c, "keep"))
    old = pro._measure(rows)["coverage"]
    assert old["discover_inputs"]["unknown"] == len(items)
    assert old["discover_inputs"]["inputs"] is None
    for (c, _), item in zip(rows, items, strict=True):
        c["b1_input_v1"] = model.input_state(item)
    new = pro._measure(rows)["coverage"]
    assert new["discover_inputs"] == dict(
        known=7,
        unknown=0,
        inputs=dict(missing=2, zero=2, negative=1, positive=2),
        suppressed=4,
        suppressed_positive=1,
    )
    assert new["probabilities"] == old["probabilities"]
    c["b1_input_v1"]["suppressed"] = 1
    with pytest.raises(ValueError, match="Discover source"):
        pro._measure(rows)
