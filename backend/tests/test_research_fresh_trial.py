"""Synthetic inputs for fresh trial contracts, never customer evidence."""

from contextlib import closing
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import random
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests import test_research_prospective as fixtures
from tests.test_research_prospective import make_plan, write, export
from tools.research_loop import (
    fresh_trial as trial,
    prospective as pro,
    stage_batches as stages,
)
from tools.research_loop.combo_engine import _combo_feature_vector
from tools.research_loop.single_engine import extract_low_prior_flags, MarketItem
from tools.research_loop.topic_priors import flags, features
from tools.research_loop.schema import init_warehouse

warehouse = fixtures.warehouse


@pytest.fixture(autouse=True)
def trial_clock(monkeypatch):
    class Clock(datetime):
        tick = datetime(2026, 12, 22, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            cls.tick += timedelta(seconds=1)
            return cls.tick.astimezone(tz) if tz else cls.tick.replace(tzinfo=None)

    monkeypatch.setattr(stages, "datetime", Clock)
    monkeypatch.setattr(pro, "datetime", Clock)
    monkeypatch.setattr(fixtures, "datetime", Clock)


@pytest.mark.parametrize(
    "topic,fields",
    [
        ("soccer", dict(llm_sport_category="soccer")),
        ("esports", dict(category="e-sports")),
        ("foreign_politics", dict(category="politics", geo_anchor="fr:paris")),
        (
            "state_city_politics",
            dict(geo_anchor="us:ma", predicate_family="election_win"),
        ),
        ("commodity_crypto_stock", dict(is_crypto=1)),
    ],
)
def test_soft_covariates_on_both_ranks(topic, fields):
    a = MarketItem("s", "title", "statement", **fields)
    assert extract_low_prior_flags(a)[topic] == 1
    with_topic = features([{}, fields])
    assert with_topic == features([fields, {}])
    assert _combo_feature_vector("G1", with_topic) != _combo_feature_vector(
        "G1", features([{}, {}])
    )
    assert not any(flags(dict(geo_anchor="fr:paris", category="weather")).values())


def rubric(x=3.5):
    return dict(snap=4, humor=3, lift=3, play=x)


def evidence(wh):
    with closing(init_warehouse(wh)) as conn, conn:
        conn.execute("UPDATE catalog_snapshots SET exported_at='2026-12-21T01:00:00Z'")
        conn.execute("UPDATE market_atoms SET canonical_proposition=raw_title")
    return dict(
        through_wave=7,
        reserved=[dict(atom_id="vault", primary_entity="Reserved Fixture")],
        grader_id="test-grader",
        snapshot_id="fixture",
        public_inventory=True,
        complete_history=True,
        waves={
            str(i): [dict(atom_id=f"old{i}", primary_entity=f"Story {i}")]
            for i in range(1, 8)
        },
        first_public_at={str(i): "2026-12-20T00:00:01Z" for i in range(100)},
        scores={},
    )


def start(wh, e):
    with closing(init_warehouse(wh)) as db:
        from tools.research_loop.exposure import offer_components

        deny, components = offer_components(db, "test-grader")
        return trial.FreshTrial(
            db, e, components, deny, "test-grader", datetime(2026, 12, 22, tzinfo=UTC)
        )


def test_prior_wave_alias_transitive_quarantine_and_decimal_budget(warehouse):
    e = evidence(warehouse)
    with closing(init_warehouse(warehouse)) as db, db:
        db.execute(
            "UPDATE market_atoms SET alias_subject_id='ent_Will_Story_1' WHERE atom_id='0'"
        )
        db.execute(
            "UPDATE market_atoms SET canonical_proposition='item 0' WHERE atom_id='1'"
        )
        db.execute("UPDATE market_atoms SET is_sealed_eval=1 WHERE atom_id='3'")
        db.execute(
            "UPDATE market_atoms SET alias_subject_id='ent_Red_Sea' WHERE atom_id IN ('3','4')"
        )
    e["first_public_at"]["2"] = "2026-12-19T23:59:59Z"
    e["first_public_at"]["5"] = "2026-12-22T00:00:00Z"
    t = start(warehouse, e)
    assert not t.allowed.intersection(map(str, range(6)))
    assert "6" in t.allowed

    def member(i):
        return dict(atom_id=str(i), category="esports")

    for i, x in enumerate((3.4, 3.5, 3.7, 3.6), 6):
        t.scores[str(i)] = dict(members=[str(i)], rubric=rubric(x))
    assert t.prepare([(str(i), [member(i)]) for i in range(6, 10)], combo=False) == {
        "8",
        "9",
    }
    t.scores["p"] = dict(members=["10", "11"], rubric=rubric(4), e2=0.9)
    assert not t.prepare([("p", [member(10), member(11)])], combo=True)
    assert trial.tenths(rubric(3.5)) == 135
    with pytest.raises(ValueError):
        trial.tenths(rubric(3.49))
    e["waves"].pop("4")
    with pytest.raises(ValueError, match="earlier wave"):
        start(warehouse, e)


def test_fresh_precommitted_model_only_comparison(warehouse):
    t = start(warehouse, evidence(warehouse))
    direct, controls, atoms = [], [], []
    for prefix, n in trial.PAIR_QUOTAS.items():
        for _ in range(n):
            i = len(atoms)
            key = f"k{i}"
            ids = [str(i), str(i + 1)]
            members = [
                dict(
                    atom_id=x,
                    story_cluster_id=x,
                    p_market=0.2,
                    volume_24h=30,
                    familiarity_score=3,
                )
                for x in ids
            ]
            t.scores[key] = dict(
                members=ids, rubric=rubric((31 + i % 10) / 10), e2=(100 - i) / 100
            )
            assert t.prepare([(key, members)], combo=True) == {key}
            atoms.extend(members)
            control = prefix == "matched_random_control"
            pool = controls if control else direct
            pool.append(
                SimpleNamespace(
                    combo_id=key,
                    atom_ids=tuple(ids),
                    score=i / 100,
                    generator=prefix if control else prefix + "_test",
                )
            )
    assert t.interleave(direct, 0) == t.interleave(direct[::-1], 0)
    assert [x.combo_id for x in t.interleave(direct, 0)[:2]] == [
        direct[-1].combo_id,
        direct[0].combo_id,
    ]
    chosen = stages._select_batch_2_combos(
        direct,
        controls,
        atoms,
        random.Random(472),
        require_verified=True,
        fresh_pairs=True,
    )
    assert len(chosen) == 50
    assert len({c["match"]["anchor"] for c in chosen if c["match"]}) == 10
    entries = [
        dict(
            combo_id=c.combo_id,
            score=c.score,
            atom_ids=list(c.atom_ids),
            generator=c.generator,
            match=row["match"],
            acquisition_arm=row["acquisition_arm"],
        )
        for row in chosen
        for c in [row["candidate"]]
    ]
    t.bind(entries, True)
    cards = [dict(e, target_key=e["combo_id"]) for e in entries]
    for i, c in enumerate(sorted(cards, key=lambda c: -c["score"]), 1):
        c["predictions"] = {
            "M_combo_prior_v1": dict(utility_score=c["score"], rank_in_universe=i)
        }
    assert trial.validate(cards, 2)
    for key, value in (("scores", 2), ("scores", False), ("ranks", True)):
        invalid = deepcopy(cards)
        first = min(invalid, key=lambda c: c["fresh_v1"]["ranks"]["e2"])
        first["fresh_v1"][key]["e2"] = value
        with pytest.raises(ValueError, match="incomplete same-pair trial"):
            trial.validate(invalid, 2)
    answers = [
        (c, "great" if i < 5 else "keep" if i < 40 else "dull")
        for i, c in enumerate(cards)
    ]
    result = trial.report(answers)
    assert result == trial.report(answers[::-1])
    assert result["model_only"]["n"] == 40
    assert result["all_including_controls"]["n"] == 50
    for population, n in (("model_only", 40), ("all_including_controls", 50)):
        paired = result[population]["paired_yield"]
        assert paired["judged_pool_n"] == n
        assert len(paired["comparisons"]) == 6
        assert {row["slots"] for row in paired["comparisons"]} == {n // 5, 20}
        assert any(
            row["baseline"] == "e2" and row["challenger"] == "standalone_agnostic"
            for row in paired["comparisons"]
        )
    # A missing top twenty must never be filled with controls.
    subset = [
        (dict(c, acquisition_arm="matched_random_control") if i >= 18 else c, g)
        for i, (c, g) in enumerate(answers)
    ]
    with pytest.raises(ValueError, match="control role"):
        trial.report(subset)
    anchors = {c["match"]["anchor"] for c in cards if c["match"]}
    subset = deepcopy(
        sorted(
            answers, key=lambda p: not (p[0]["match"] or p[0]["target_key"] in anchors)
        )[:28]
    )
    for method in trial.METHODS:
        for rank, (c, _) in enumerate(
            sorted(subset, key=lambda p: p[0]["fresh_v1"]["ranks"][method]), 1
        ):
            c["fresh_v1"]["ranks"][method] = rank
            if method == "prior":
                c["predictions"]["M_combo_prior_v1"]["rank_in_universe"] = rank
    partial = trial.report(subset)
    assert partial["model_only"]["top20_vs_prior"] == {}
    assert "e2" in partial["all_including_controls"]["top20_vs_prior"]
    assert result["model_only"]["prior"]["playable_auc"] is None
    assert result["all_including_controls"]["prior"]["playable_auc"] == 0
    assert result["model_only"]["standalone_agnostic"]["distinct_scores"] == 5
    best = [
        (c, "great" if c["fresh_v1"]["ranks"]["e2"] <= 20 else "keep") for c in cards
    ]
    compared = trial.report(best)["model_only"]["top20_vs_prior"]["e2"]
    assert compared["method_a"] == "prior" and compared["method_b"] == "e2"
    assert compared["delta_great"] == -20
    assert compared["challenger_minus_prior"] == 20
    assert compared["p_prior_greater"] == 1
    assert compared["p_challenger_greater"] == pytest.approx(1 / 137846528820)
    assert compared["challenger_minus_prior_bounds"] == [20, 20]
    assert not compared["cutoff_tie_sensitive"]

    # The frozen key order alone can make an all-tied rubric look perfect.
    tied = []
    for i, c in enumerate(sorted(cards, key=lambda c: c["target_key"])):
        d = c["fresh_v1"]
        d["tenths"] = 140
        d["features"].update({"tier2_" + k: 3.5 for k in trial.RUBRIC})
        d["scores"].update(standalone_agnostic=14, prior=i)
        d["ranks"].update(standalone_agnostic=i + 1, prior=len(cards) - i)
        c["predictions"]["M_combo_prior_v1"].update(
            utility_score=i, rank_in_universe=len(cards) - i
        )
        tied.append((c, "great" if i < 20 else "keep"))
    for pool in trial.report(tied).values():
        challenger = pool["standalone_agnostic"]
        assert challenger["great_auc"] == 0.5
        assert challenger["distinct_scores"] == 1
        assert challenger["top20_tied"]
        comparison = pool["top20_vs_prior"]["standalone_agnostic"]
        assert comparison["cutoff_tie_sensitive"]
        assert comparison["prior_great_range"] == [0, 0]
        assert comparison["challenger_great_range"] == [0, pool["counts"]["great"]]
        assert comparison["challenger_minus_prior_bounds"] == [
            0,
            comparison["challenger_minus_prior"],
        ]
    cards[0]["fresh_v1"]["ranks"]["e2"] = 0
    with pytest.raises(ValueError, match="ranks"):
        trial.report(answers)


def late_comparison(warehouse, member, *, reverse=False, grader="test-grader"):
    """Replay history on a copy so a rejected check cannot affect the next one."""
    from tempfile import mkdtemp
    from tests.test_research_grade_checks import _comparison
    from tools.research_loop import atomize
    from tools.research_loop.reconcile import reconcile_all_grades

    folder = Path(mkdtemp(dir=warehouse.parent))
    copy = folder / warehouse.name
    with closing(init_warehouse(warehouse)) as original, closing(
        init_warehouse(copy)
    ) as db, db:
        original.backup(db)
        title = db.execute(
            "SELECT raw_title FROM market_atoms WHERE atom_id=?", (member,)
        ).fetchone()[0]
        other = title.replace(" ", "_")
        assert other != title and trial.subject_keys(other) & trial.subject_keys(title)
        db.execute(
            """INSERT INTO market_atoms
            (atom_id,snapshot_id,source,external_id,atom_kind,raw_title,canonical_proposition,
            book_valid,taste_valid,twin_equivalence_id,entailment_group_id,alias_subject_id,story_cluster_id,cv_fold)
            VALUES('earlier','fixture','fixture','alternate','binary_market',?,?,0,0,?,?,?,'other-story',1)""",
            (
                other,
                other,
                atomize._make_twin_equivalence_id(other),
                atomize._make_entailment_group_id(other),
                atomize._make_alias_subject_id(other),
            ),
        )
    row = _comparison()
    row["grader_id"] = grader
    left, right = "fun:fixture:alternate", "fun:fixture:unresolved"
    if reverse:
        left, right = right, left
    row["shown"]["comparison"].update(left_keys=[left], right_keys=[right])
    page = write(
        folder / "early.json",
        dict(grades=[row], count=1, total=1, offset=0, limit=50, has_more=False),
    )
    reconcile_all_grades(
        copy,
        folder / "missing.sqlite",
        sources_config={"comparisons_861": page},
        founder_id="test-grader",
    )
    with closing(init_warehouse(copy)) as db:
        assert (
            db.execute(
                "SELECT atom_id FROM comparison_exposure WHERE grader_id=?", (grader,)
            ).fetchone()[0]
            == "earlier"
        )
    return copy


def check_late_history(warehouse, plan, members, stage, answers=None):
    from tools.research_loop.push_to_grade import verify_handoff

    n = plan["batch"]
    for i, member in enumerate(members):
        db = late_comparison(warehouse, member, reverse=bool(i % 2))
        with pytest.raises(ValueError, match="ineligible"):
            if stage == "freeze":
                pro.freeze_batch(
                    db, db.parent, batch=n, plan_path=write(db.parent / "plan", plan)
                )
            elif stage == "handoff":
                with closing(init_warehouse(db)) as conn:
                    verify_handoff(
                        conn, n, pro._read(warehouse.parent / f"study_{n}_blind.json")
                    )
            else:
                pro.evaluate_batch(
                    db, batch=n, grades_path=write(db.parent / "return", answers)
                )
    if stage == "freeze":
        db = late_comparison(warehouse, members[0], grader="another-grader")
        pro.freeze_batch(
            db, db.parent, batch=n, plan_path=write(db.parent / "plan", plan)
        )


def test_fresh_singles_freeze_replay_and_grade_join(warehouse, tmp_path):
    e = evidence(warehouse)
    ranks = {
        name: [
            dict(atom_id=str(i), predicted_grade="keep", utility_score=i / 100)
            for i in range(100)
        ]
        for name in (*stages.FIXED_MODELS, "B2_FunRank_Hashed", "E1_SingleStack")
    }

    def offer():
        return stages.stage_batches_1_and_2(
            warehouse,
            tmp_path,
            single_rankings=ranks,
            combo_candidates=[],
            grader_id="test-grader",
            fresh_evidence=e,
            require_verified=True,
        )

    # Two otherwise unrelated high-ranked stories share wording via an
    # unrankable row. Use only one, and refill from the untouched inventory.
    with closing(init_warehouse(warehouse)) as conn, conn:
        conn.execute("""UPDATE market_atoms SET book_valid=0,raw_title='item_99',
            canonical_proposition='item 98' WHERE atom_id='70'""")
    first = offer()
    assert first["batch_1"]["count"] == 50
    assert first["predictions_logged"] == 200
    for rows in ranks.values():
        rows.reverse()
    assert offer()["predictions_logged"] == 0
    f = Path(first["batch_1"]["private_key_path"])
    original = f.read_bytes()
    f.unlink()
    with closing(init_warehouse(warehouse)) as conn:
        assert stages.resume_proposal(conn, tmp_path, 1)["predictions_logged"] == 0
        assert f.read_bytes() == original
        conn.execute("UPDATE prospective_predictions SET utility_score=0")
        with pytest.raises(ValueError, match="changed first"):
            stages.resume_proposal(conn, tmp_path, 1)
        conn.rollback()
    key = json.loads(f.read_text())
    assert len({"98", "99"} & {c["atom_id"] for c in key["entries"]}) == 1
    plan = make_plan(1, proposal=key["proposal_sha256"])
    chosen = [key["entries"][0]["atom_id"]]
    check_late_history(warehouse, plan, chosen, "freeze")
    pro.freeze_batch(
        warehouse, tmp_path, batch=1, plan_path=write(tmp_path / "plan", plan)
    )
    assert "fresh_v1" not in (tmp_path / "study_1_blind.json").read_text()
    check_late_history(warehouse, plan, chosen, "handoff")
    grades = export(warehouse, 1, ["great", "keep", "dull", "keep", "dull"] * 10)
    check_late_history(warehouse, plan, chosen, "evaluate", grades)
    report = pro.evaluate_batch(
        warehouse, batch=1, grades_path=write(tmp_path / "grades", grades)
    )
    assert sum(report["structured_by_shape"]["single"]["counts"].values()) == 44
    assert sum(report["by_shape"]["single"]["counts"].values()) == 50


@pytest.mark.parametrize("interrupted, competitive", [(False, False), (True, False), (True, True)])
def test_frozen_pairs_through_both_study_joins(
    warehouse, tmp_path, monkeypatch, interrupted, competitive
):
    """Exercise the real two-study protocol, with fixture-only Tier 2 receipts."""
    from tools.research_loop import combo_verification as verifier

    e = evidence(warehouse)
    members = []
    candidates = []
    bindings, displays = {}, {}
    with closing(init_warehouse(warehouse)) as db, db:
        quotas = trial.PAIR_QUOTAS
        if competitive:
            quotas = {"G1": 40, "matched_random_control": 10}
            e["through_wave"] = 8
            e["waves"]["8"] = [{"atom_id": "past"}]
            e["pair_features"] = ["snap", "humor", "lift", "play"]
            e["screen"] = {str(i): dict(
                asset="none", sport="none", politics="none", weather="none",
                salience_0_4=3, entity_cluster=str(i),
            ) for i in range(200)}
            db.execute("UPDATE market_atoms SET volume_24h=42")
        for prefix, count in quotas.items():
            for _ in range(count):
                i = len(candidates)
                key = f"fixture-{i}"
                ids = tuple(str(100 + 2 * i + j) for j in range(2))
                names = tuple(f"item {k}" for k in ids)
                prompt = f"Which is more likely in round {i}?"
                for k, name in zip(ids, names, strict=True):
                    db.execute(
                        """INSERT INTO market_atoms
                    (atom_id,snapshot_id,source,external_id,atom_kind,raw_title,canonical_proposition,
                    book_valid,taste_valid,twin_equivalence_id,entailment_group_id,story_cluster_id,cv_fold,
                    p_market,category,resolution_date)
                    VALUES(?,'fixture','toy',?,'binary_market',?,?,1,1,?,?,?,1,.41,'culture','2027-04-05T00:00:00Z')""",
                        (k, k, name, name, k, k, k),
                    )
                    if competitive:
                        # This nonplayable row shares only a screen cluster
                        # with the selected leg. A future comparison can
                        # reference its wording without naming the leg.
                        alias = f"shadow-{k}"
                        db.execute(
                            """INSERT INTO market_atoms
                            (atom_id,snapshot_id,source,external_id,atom_kind,
                             raw_title,canonical_proposition,book_valid,taste_valid,
                             twin_equivalence_id,entailment_group_id,story_cluster_id,cv_fold)
                            VALUES(?,'fixture','toy',?,'binary_market',?,?,0,0,?,?,?,1)""",
                            (alias, alias, f"shadow {k}", f"shadow {k}", alias, alias, alias),
                        )
                        e["screen"][alias] = e["screen"][k]
                        db.execute(
                            "UPDATE market_atoms SET p_market=?,volume_24h=42 WHERE atom_id=?",
                            (0.51 if k == ids[1] else 0.41, k),
                        )
                    e["first_public_at"][k] = "2026-12-20T00:00:01Z"
                    members.append(
                        dict(
                            atom_id=k,
                            story_cluster_id=k,
                            event_linked=0,
                            is_sealed_eval=0,
                            category="culture",
                            p_market=0.51 if competitive and k == ids[1] else 0.41,
                            volume_24h=42,
                            familiarity_score=3,
                        )
                    )
                control = prefix == "matched_random_control"
                generator = prefix if control else prefix + "_trial"
                if competitive and not control:
                    generator = "G1_parallel_family"
                bindings[key, ids] = (
                    "control"
                    if control
                    else ("coincidence" if prefix == "G5" else "verified")
                )
                displays[key, ids] = pro.sha256_json(
                    dict(prompt=prompt, member_titles=names)
                )
                e["scores"][key] = dict(
                    members=list(ids), rubric=rubric((30 + i % 11) / 10), e2=i / 50
                )
                if competitive:
                    e["scores"][key]["p_great"] = 0.99 if control else 0.2
                candidates.append(
                    SimpleNamespace(
                        combo_id=key,
                        atom_ids=ids,
                        titles=names,
                        prompt=prompt,
                        probabilities=(0.41, 0.51 if competitive else 0.41),
                        entities=names,
                        generator=generator,
                        headline="",
                        bridge_reason="",
                        context_line="",
                        score=i / 50,
                        synergy_score=0.7,
                        w1_score=4,
                        w1_predicted_grade="keep",
                        w1_vector=dict(a=1, b=1, c=1, d=1, e=0),
                    )
                )
    monkeypatch.setattr(stages, "_load_valid_atoms", lambda *a, **kw: members)
    monkeypatch.setattr(verifier, "verified_combinations", lambda db, cs: cs)
    monkeypatch.setattr(verifier, "verified_bindings", lambda db: bindings)
    monkeypatch.setattr(verifier, "verified_display_sha", lambda db: displays)
    ranks = {
        name: [
            dict(atom_id=str(i), predicted_grade="keep", utility_score=i / 100)
            for i in range(100)
        ]
        for name in (*stages.FIXED_MODELS, "B2_FunRank_Hashed", "E1_SingleStack")
    }

    for row in ranks["B1_Discover_Incumbent"]:
        row.update(b1_input_v1=dict(input="missing", suppressed=False), utility_score=0)

    ranks["E1_SingleStack"].extend(
        dict(
            atom_id=str(i),
            predicted_grade="keep",
            utility_score=(200 - i) / 200,
            p_great=(200 - i) / 200,
        )
        for i in range(100, 200)
    )

    def propose():
        return stages.stage_batches_1_and_2(
            warehouse,
            tmp_path,
            single_rankings=ranks,
            combo_candidates=candidates[:40],
            control_combo_candidates=candidates[40:],
            require_verified=True,
            grader_id="test-grader",
            fresh_evidence=e,
        )

    from tools.research_loop import checkpoints

    if competitive:
        for row in ranks["E1_SingleStack"]:
            row["p_great"] = 0.35
        # Controls cannot rescue a slate. Fail atomically, before any
        # forecast or deck is published, then rerun with eligible fixtures.
        with pytest.raises(ValueError, match="Great forecast floor"):
            propose()
        with closing(init_warehouse(warehouse)) as db:
            assert db.execute("SELECT COUNT(*) FROM prospective_predictions").fetchone()[0] == 0
        e["scores"]["fixture-0"]["p_great"] = 0.35

    # A permutation of roles or a self-consistent reversed prior can
    # preserve the original quotas and all displayed evidence.
    if not interrupted:
        bind = trial.FreshTrial.bind

        def corrupted(self, entries, combo):
            bind(self, entries, combo)
            if not combo:
                return
            if case == "control role":
                control = next(e for e in entries if e["match"])
                anchor = next(
                    e for e in entries if e["combo_id"] == control["match"]["anchor"]
                )
                control["acquisition_arm"], anchor["acquisition_arm"] = (
                    anchor["acquisition_arm"],
                    control["acquisition_arm"],
                )
            elif case.startswith("e2"):
                for e in entries:
                    data = e["fresh_v1"]
                    rank = data["ranks"]["e2"]
                    if case == "e2 reversal":
                        data["scores"]["e2"] = (rank - 1) / len(entries)
                        data["ranks"]["e2"] = len(entries) + 1 - rank
                    elif case == "e2 range":
                        data["scores"]["e2"] += 2
                    elif case == "e2 source":
                        data["scores"]["e2"] /= 2
                        self.scores[e["combo_id"]]["e2"] = data["scores"]["e2"]
                    else:
                        data["scores"]["e2"] /= 2
            else:
                for e in entries:
                    data = e["fresh_v1"]
                    data["scores"]["prior"] = 1 - data["scores"]["prior"]
                    data["ranks"]["prior"] = len(entries) + 1 - data["ranks"]["prior"]

        from tools.research_loop import combo_audit

        bind_members = combo_audit.bind_member_test

        def changed_members(entries, forecasts, **kwargs):
            bind_members(entries, forecasts, **kwargs)
            selected = [e for e in entries if "member_test_v1" in e]
            assert len(selected) == 40
            if case == "member omitted":
                del selected[0]["member_test_v1"]
            elif case == "member whole":
                selected[0]["member_test_v1"]["whole"]["score"] += 0.1
            else:
                for entry in selected:
                    result = entry["member_test_v1"]["with_e1"]
                    result["score"] = 1 - result["score"]
                    result["rank"] = 41 - result["rank"]

        for case in (
            "member omitted",
            "member whole",
            "member reversal",
            "control role",
            "original combination prior",
            "e2 reversal",
            "e2 range",
            "e2 monotone",
            "e2 source",
        ):
            with monkeypatch.context() as patch:
                if case.startswith("member"):
                    patch.setattr(combo_audit, "bind_member_test", changed_members)
                else:
                    patch.setattr(trial.FreshTrial, "bind", corrupted)
                original = deepcopy(e)
                with pytest.raises(
                    ValueError,
                    match="source" if case.startswith(("e2", "member")) else case,
                ):
                    propose()
                e.update(original)
            with closing(init_warehouse(warehouse)) as db:
                assert pro._get(db, "proposal:" + pro.BATCH_2_ID) is None
                assert (
                    db.execute(
                        "SELECT count(*) FROM prospective_predictions"
                    ).fetchone()[0]
                    == 0
                )

    with closing(init_warehouse(warehouse)) as conn:
        if interrupted:

            def interrupt(*args):
                raise OSError("interrupted publication")

            with monkeypatch.context() as patch:
                patch.setattr(stages, "_publish", interrupt)
                with pytest.raises(OSError, match="interrupted publication"):
                    checkpoints.stage(conn, "propose-fresh", propose)
            for n in (2, 2, 1):
                stages.resume_proposal(conn, tmp_path, n)
                receipt = checkpoints.receipt(conn, "propose-fresh")
                assert receipt["state"] == ("complete" if n == 1 else "interrupted")
            result = receipt["result"]
            assert result["predictions_logged"] == 0
        else:
            result = checkpoints.stage(conn, "propose-fresh", propose)
            assert result["predictions_logged"] == 250
        assert (
            conn.execute("SELECT count(*) FROM prospective_predictions").fetchone()[0]
            == 250
        )
    for n in (1, 2):
        key = json.loads(Path(result[f"batch_{n}"]["private_key_path"]).read_text())
        plan = make_plan(n, proposal=key["proposal_sha256"])
        if n == 2:
            with closing(init_warehouse(warehouse)) as db:
                prior = pro._get(db, pro._study(1) + ":result")
            for receipt in plan["receipts"].values():
                receipt["prior_result_sha256"] = pro.sha256_json(prior)
            chosen = [
                next(c for c in key["entries"] if bool(c.get("match")) == control)[
                    "atom_ids"
                ][int(interrupted)]
                for control in (False, True)
            ]
            if competitive:
                chosen = [f"shadow-{k}" for k in chosen]
                with closing(init_warehouse(warehouse)) as db:
                    # Roll back damage on close so the original can proceed.
                    db.execute(
                        "UPDATE run_metadata SET value_json='{}' "
                        "WHERE key LIKE 'exposure_partition:%'"
                    )
                    cards = pro._get(db, "proposal:" + stages.BATCH_2_ID)
                    with pytest.raises(ValueError, match="changed exposure partition"):
                        pro._design(db, warehouse, plan, cards, n)
            check_late_history(warehouse, plan, chosen, "freeze")
        pro.freeze_batch(
            warehouse, tmp_path, batch=n, plan_path=write(tmp_path / "plan", plan)
        )
        assert "fresh_v1" not in (tmp_path / f"study_{n}_blind.json").read_text()
        assert "b1_input_v1" not in (tmp_path / f"study_{n}_blind.json").read_text()
        if n == 2:
            check_late_history(warehouse, plan, chosen, "handoff")
        answers = export(warehouse, n, ["great", "dull", "keep", "dull", "dull"] * 10)
        if n == 2:
            check_late_history(warehouse, plan, chosen, "evaluate", answers)
        report = pro.evaluate_batch(
            warehouse, batch=n, grades_path=write(tmp_path / "return", answers)
        )
        if n == 1:
            coverage = report["by_shape"]["single"]["coverage"]["discover_inputs"]
            assert coverage["known"] == coverage["inputs"]["missing"] == 50
            assert coverage["suppressed"] == coverage["unknown"] == 0
    assert report["member_test_v1"]["pair"]["covered"] == 40
    assert report["fresh_trial"]["model_only"]["n"] == 40
    assert report["fresh_trial"]["all_including_controls"]["n"] == 50
    if competitive:
        assert report["fresh_trial"]["model_only"]["great_forecast"]["calls"] == 1
        assert report["fresh_trial"]["all_including_controls"]["great_forecast"]["calls"] == 11
