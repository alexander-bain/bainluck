"""Offline invariants for retrospective, aggregate-only research benchmarks."""

from __future__ import annotations

import json
import math
import struct
import sys
from dataclasses import replace
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.research_loop import eval_harness as ev
from tools.research_loop import single_engine as engine
from tools.research_loop.gemini_adapter import SLOT_MODEL
from tools.research_loop.schema import init_warehouse
from tools.research_loop.semantics import _VERSION


def _item(index: int) -> engine.MarketItem:
    name = f"fixture-{index}"
    grade = ["keep", "great", "dull"][index % 3]
    return engine.MarketItem(
        atom_id=name,
        item_key=f"key-{index}",
        raw_title=name,
        canonical_proposition=name,
        cv_fold=index % 5,
        story_cluster_id=f"story-{index}",
        canonical_grade=grade,
        ordinal_target={"keep": 1, "great": 2, "dull": 0}[grade],
        cached_8_traits_json=json.dumps(dict.fromkeys(engine.FUN_RANK_FIELDS, 1)),
    )


def test_tie_handling_and_malformed_predictions() -> None:
    assert ev._roc_auc([1, 0, 1, 0], [1, 1, 2, 0]) == pytest.approx(0.875)
    assert ev._roc_auc([0], [0.5]) is None
    for y in ([0, 1], [1, 0]):
        assert ev._average_precision(y, [1, 1]) == 0.5
    with pytest.raises(ValueError):
        ev._roc_auc([1, 0], [1])
    with pytest.raises(ValueError):
        ev._average_precision([1, 0], [math.nan, 0])

    rows = [_item(i) for i in range(3)]
    preds = engine.B0_Random().predict(rows)
    for bad in (
        preds[:2],
        preds[::-1],
        [replace(preds[0], p_great=math.nan), *preds[1:]],
    ):
        with pytest.raises(ValueError):
            ev._compute_slice_metrics(rows, bad)
    for duplicate in (
        rows[0],
        replace(rows[1], item_key=rows[0].item_key),
        replace(rows[0], item_key="other"),
    ):
        with pytest.raises(ValueError, match="duplicate"):
            ev._compute_slice_metrics([rows[0], duplicate], preds[:2])


@pytest.mark.parametrize("invalid", [0, -0.1, 1.1, math.nan, math.inf])
def test_hajek_invalid_propensity_is_never_imputed(invalid: float) -> None:
    with pytest.raises(ValueError):
        ev.hajek_ipw_estimate([0.0], [invalid])


def test_exact_test_uses_only_differing_distinct_slots() -> None:
    perm = ev.exact_discordant_permutation_test(
        {"a", "b", "c"}, {"a", "d", "e"}, {"a", "b", "c"}
    )
    assert perm["slots_per_arm"] == 3
    assert perm["shared_great"] == 1
    assert perm["discordant_great_a"] == 2
    assert perm["discordant_great_b"] == 0
    assert perm["p_value_one_sided"] == pytest.approx(1 / 6)
    same = ev.exact_discordant_permutation_test({"a"}, {"a"}, {"a"})
    assert same["p_value_two_sided"] == 1.0
    with pytest.raises(ValueError):
        ev.exact_discordant_permutation_test({"a"}, {"a", "b"}, {"a"})


def test_fold_repair_and_pair_guard_are_label_blind_and_transitive() -> None:
    rows = [_item(i) for i in range(12)]
    rows[0].alias_subject_id = "subject"
    rows[2].entailment_group_id = "shared"
    rows[3].entailment_group_id = "shared"
    rows[4].canonical_proposition = rows[5].canonical_proposition
    bridge = replace(
        _item(100),
        alias_subject_id="subject",
        story_cluster_id=rows[1].story_cluster_id,
    )
    left = engine.PairwisePair("one", bridge, _item(25))
    right = engine.PairwisePair("two", _item(26), rows[1])
    safe = engine.PairwisePair("three", _item(25), _item(26))
    sealed = engine.PairwisePair(
        "four", _item(27), replace(_item(28), is_sealed_eval=1)
    )
    pairs = [left, right, safe]
    assert ev._filter_non_leaking_pairs([*pairs, sealed], rows[:1]) == [safe]
    folds, _ = ev._build_leak_free_folds(rows, pairs=pairs)
    assert folds[0] == folds[1]
    assert folds[2] == folds[3]
    assert folds[4] == folds[5]
    assert len(set(folds)) == 5
    flipped = [replace(it, canonical_grade="keep", ordinal_target=1) for it in rows]
    assert ev._build_leak_free_folds(flipped, pairs=pairs)[0] == folds
    assert ev._build_leak_free_folds(flipped[::-1], pairs=pairs)[0] == folds[::-1]
    with pytest.raises(AssertionError):
        ev._check_zero_leakage(rows, [i % 5 for i in range(len(rows))], 5, pairs=pairs)
    with pytest.raises(ValueError):
        ev._build_leak_free_folds(rows, pairs=[sealed])


def test_no_vault_reads_and_no_accidental_empty_warehouse(tmp_path: Path) -> None:
    path = tmp_path / "missing.sqlite"
    for fn in (ev.run_single_cv_benchmark, ev.run_characterized_pool_cv_benchmark):
        with pytest.raises(ValueError, match="sealed"):
            fn(path, include_sealed=True)
    assert not path.exists()


def _fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[engine.MarketItem]
) -> Path:
    path = tmp_path / "dev.sqlite"
    init_warehouse(path).close()
    monkeypatch.setattr(
        ev,
        "load_training_dataset",
        lambda conn, include_sealed, grader_id: {
            "items": rows,
            "pairs": [],
            "stats": {},
        },
    )
    return path


def test_only_complete_traits_and_exact_matching_denominators(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_item(i) for i in range(25)]
    malformed = [
        "{}",
        "bad",
        '{"familiarity": 1}',
        *(
            json.dumps({**json.loads(rows[0].cached_8_traits_json), "novelty": invalid})
            for invalid in (math.inf, -1, 5, math.nan, None, True)
        ),
    ]
    for i, raw in enumerate(malformed):
        rows.append(replace(_item(100 + i), cached_8_traits_json=raw))
    path = _fixture(tmp_path, monkeypatch, rows)
    result = ev.run_characterized_pool_cv_benchmark(path)
    assert result["status"] == "ok"
    assert result["excluded_incomplete_traits"] == len(malformed)
    assert result["admitted_missing_traits"] == 0
    assert result["n_items"] == 25
    assert "fixture-" not in json.dumps(result, allow_nan=False)
    methods = result["models"]
    assert {
        "B1_Discover_Incumbent",
        "B2_FunRank_Hashed",
        "E1_Unstacked",
        "E1_SingleStack_WithGeminiTraits",
        "E1_SingleStack_NoTraits",
    } <= methods.keys()
    for report in methods.values():
        pooled = report["pooled_oof"]
        assert pooled["n"] == 25
        assert pooled["great_at_20"] + pooled["keep_at_20"] + pooled["dull_at_20"] == 20
        assert pooled["great_precision_at_20"] == pooled["great_at_20"] / 20
        assert pooled["great_recall_at_20"] == pooled["great_at_20"] / pooled["n_great"]
    test = result["comparisons"]["WithGeminiTraits_vs_NoTraits"]["exact_test_top20_raw"]
    # The pooled list fills 20, but no individual model ranked 20 held cards.
    assert test["status"] == "insufficient_slots"
    assert "p_value_one_sided" not in test
    assert all(m["mean_per_fold"]["great_at_20"] is None for m in methods.values())


def test_partial_catalog_never_enables_dense_features(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [
        replace(
            _item(i),
            model_version=_VERSION + ":" + SLOT_MODEL,
            primary_entity="masked",
            macro_domain="masked",
            predicate_family="masked",
            novelty_score=3,
            embedding_f32=struct.pack("<768f", *([1.0] * 768)),
            extra_json=json.dumps(
                {
                    "tier1_slot_model": SLOT_MODEL,
                    "tier1_slots_abstained": False,
                    "tier1_admitted_fields": ["novelty_0_4"],
                }
            ),
        )
        for i in range(25)
    ]
    assert engine.complete_tier1(rows)
    configs = {name: factory() for name, factory in ev._model_factories(tier1=True)}
    assert (
        configs["E1_SingleStack"].use_tier1 and configs["E1_SingleStack"].use_b2_stack
    )
    assert (
        configs["E1_Unstacked"].use_tier1 and not configs["E1_Unstacked"].use_b2_stack
    )
    assert not configs["E1_SingleStack_NoTraits"].use_tier1
    assert not configs["E1_SingleStack"].use_cached_traits
    path = _fixture(tmp_path, monkeypatch, rows)
    partial = replace(_item(100), cached_8_traits_json=None)
    monkeypatch.setattr(ev, "_load_dev_catalog", lambda conn: [*rows, partial])
    original = engine.B0_Random.predict

    def check_blind(self, items):
        assert all(
            it.canonical_grade is None
            and it.ordinal_target is None
            and it.judgment_uid is None
            and it.primary_entity is None
            and it.macro_domain is None
            and it.predicate_family is None
            and it.embedding_f32 is None
            and it.novelty_score is None
            for it in items
        )
        return original(self, items)

    monkeypatch.setattr(engine.B0_Random, "predict", check_blind)
    # Identical primary entities now form a single exposure component.
    # Keep that negative control, then make independent entities for the
    # separate test of partial inputs and blind model features.
    assert (
        ev.run_single_cv_benchmark(path, save_to_db=False)["status"]
        == "insufficient_data"
    )
    rows[:] = [
        replace(row, primary_entity=f"subject-{i}") for i, row in enumerate(rows)
    ]
    result = ev.run_single_cv_benchmark(path, save_to_db=False)
    assert result["use_cached_traits"] is result["use_tier1"] is False
    assert "E1_SingleStack_vs_B2_FunRank_Hashed" in result["comparisons"]
    assert "E1_SingleStack_vs_E1_Unstacked" in result["comparisons"]


def test_retrieval_identical_standalone_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_item(i) for i in range(15)]
    path = _fixture(tmp_path, monkeypatch, rows)
    rows[0].alias_subject_id = "held"
    catalog = [
        *rows,
        replace(_item(101), alias_subject_id="held"),
        replace(_item(102), atom_kind="field_outcome_leg"),
        replace(_item(103), is_sealed_eval=1),
        replace(_item(104), book_valid=0),
        replace(_item(105), taste_valid=0),
        replace(_item(106), entailment_group_id="g"),
        replace(_item(107), entailment_group_id="g"),
        _item(108),
    ]
    catalog = [
        replace(it, canonical_grade=None, ordinal_target=None, item_key=None)
        for it in catalog
    ]
    monkeypatch.setattr(ev, "fetch_catalog_atoms", lambda conn, **kwargs: catalog)
    retrieval = ev.run_losco_89_great_benchmark(path, save_to_db=False)
    assert retrieval["ungraded_pool_size"] == 2
    assert retrieval["n_needles_evaluated"] == 5
    for model in retrieval["models"].values():
        assert model["n_needles"] == 5
        assert model["mean_haystack_size"] == 3
    assert ev._summarize_haystack_ranks([10, 200], [50, 200])[
        "enrichment_at_100"
    ] == pytest.approx(1 / 1.5)


def test_no_grades_does_not_estimate_lift(tmp_path: Path) -> None:
    path = tmp_path / "dev.sqlite"
    init_warehouse(path).close()
    for fn in (
        ev.run_single_cv_benchmark,
        ev.run_characterized_pool_cv_benchmark,
        ev.run_losco_89_great_benchmark,
    ):
        result = fn(path, save_to_db=False)
        assert result["status"] == "insufficient_data"
        assert not result["models"]
        assert not result.get("comparisons")


def test_underfilled_lists_are_never_per_twenty() -> None:
    rows = [replace(_item(i), alias_subject_id=f"alias-{i % 4}") for i in range(25)]
    preds = engine.B0_Random().predict(rows)
    metrics = ev._compute_slice_metrics(rows, preds)
    assert metrics["slots_at_20"] == 20
    assert metrics["diverse_slots_at_20"] == 4
    assert metrics["diverse_great_at_20"] is None
    sub = ev._compute_slice_metrics(rows[:12], preds[:12])
    assert sub["slots_at_20"] == 12
    assert sub["great_at_20"] is None
    assert sub["great_precision_at_20"] is None
    report = {"pooled_oof": metrics, "per_fold": [{**metrics, "fold": 0}]}
    diff = ev._compare_models(
        report,
        report,
        preds,
        preds,
        {r.effective_key() for r in rows if r.canonical_grade == "great"},
        {r.atom_id: 0 for r in rows},
    )
    assert diff["exact_test_top20_diverse"]["status"] == "insufficient_slots"
    assert "p_value_one_sided" not in diff["exact_test_top20_diverse"]


def test_reject_mixed_snapshots(tmp_path: Path) -> None:
    path = tmp_path / "dev.sqlite"
    conn = init_warehouse(path)
    try:
        for sid in ("one", "two"):
            conn.execute(
                "INSERT INTO catalog_snapshots VALUES(?, '2020-01-01', '', 1, 1, NULL)",
                (sid,),
            )
            conn.execute(
                """
                INSERT INTO market_atoms(atom_id,snapshot_id,source,external_id,atom_kind,
                        raw_title,canonical_proposition,twin_equivalence_id,entailment_group_id,story_cluster_id)
                VALUES(?,?,'fixture',?,'binary_market','fixture','fixture',?,?,?)
                """,
                [sid] * 6,
            )
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(ValueError, match="single catalog snapshot"):
        ev.run_single_cv_benchmark(path, save_to_db=False)


def test_exact_first_save_in_warehouse_and_no_grade_pooling(tmp_path: Path) -> None:
    path = tmp_path / "dev.sqlite"
    conn = init_warehouse(path)
    try:
        conn.executescript("""
        INSERT INTO catalog_snapshots VALUES('snap', '2020-01-01T00:00:00Z', '', 1, 0, NULL);
        INSERT INTO market_atoms(atom_id,snapshot_id,source,external_id,atom_kind,
                raw_title,canonical_proposition,twin_equivalence_id,entailment_group_id,
                story_cluster_id,cv_fold,book_valid,taste_valid)
        VALUES('a','snap','fixture','a','binary_market','fixture','fixture','t','g','s',0,1,1);
        """)
        saves = [
            ("after", "r1", "2020-01-03T00:00:00Z", "fixture"),
            ("first", "r1", "2020-01-02T00:00:00Z", "fixture"),
            ("wrong", "r1", "2020-01-01T06:00:00Z", "edited"),
            ("other", "r2", "2020-01-02T00:00:00Z", "fixture"),
        ]
        for uid, grader, at, title in saves:
            conn.execute(
                """
                INSERT INTO unified_judgments(judgment_uid, grader_id, is_founder, graded_at,
                        as_of_snapshot_id, surface, slate_id,population_regime,judgment_type,
                        target_kind,item_key,atom_ids_json,shown_text_json,raw_grade,canonical_grade,
                        ordinal_target,story_cluster_id,cv_fold,source_file)
                VALUES(?,?,1,?,'snap','label_triage','slate','fixture','ordinal_5',
                       'single_atom','a','["a"]',?,'shareable','keep',1,'s',0,'fixture')
            """,
                (uid, grader, at, json.dumps({"title": title})),
            )
        conn.commit()
        ds = engine.load_training_dataset(conn, grader_id="r1")
        assert [it.judgment_uid for it in ds["items"]] == ["first"]
    finally:
        conn.close()
    with pytest.raises(ValueError, match="grader_id"):
        ev.run_single_cv_benchmark(path, save_to_db=False)
    result = ev.run_single_cv_benchmark(path, grader_id="r1", save_to_db=False)
    assert result["n_items"] == 1
    assert result["status"] == "insufficient_data"
    assert not result["comparisons"]


def test_comparison_only_endpoints_obey_outer_fold() -> None:
    rows = [_item(i) for i in range(10)]
    first = engine.PairwisePair("one", _item(10), _item(21))
    second = engine.PairwisePair("two", _item(23), _item(15))
    valid = engine.PairwisePair("three", _item(26), _item(27))
    pairs = [first, second, valid]
    folds, meta, membership = ev._partition(rows, pairs)
    assert meta["strategy"] == "existing_verified"
    held = [it for it, f in zip(rows, folds) if f == 0]
    assert ev._filter_non_leaking_pairs(pairs, held, membership=membership) == [valid]


def test_unequal_haystacks_have_per_needle_chance_and_complete_ranks() -> None:
    result = ev._summarize_haystack_ranks([1] * 5, [1000, 100, 100, 100, 100])
    assert result["random_recall_at_100"] == pytest.approx(0.82)
    assert result["enrichment_at_100"] == pytest.approx(1 / 0.82)
    for bad in ([1], [1, 101], [0, 100]):
        with pytest.raises(ValueError, match="rank"):
            ev._summarize_haystack_ranks(bad, [100, 100])


def test_tied_thresholds_and_undefined_auc_are_not_tie_wins() -> None:
    y = [1] * 10 + [0] * 90
    for labels in (y, y[::-1]):
        assert ev._average_precision(labels, [0.5] * 100) == 0.1
        assert ev._roc_auc(labels, [0.5] * 100) == 0.5

    rows = [_item(i) for i in range(25)]
    scores = engine.B0_Random().predict(rows)
    pooled = ev._compute_slice_metrics(rows, scores)
    a = {
        "pooled_oof": pooled,
        "per_fold": [{**pooled, "fold": 0, "roc_auc_great_vs_keep": None}],
    }
    b = {
        "pooled_oof": pooled,
        "per_fold": [{**pooled, "fold": 0, "roc_auc_great_vs_keep": 0.0}],
    }
    keys = {it.effective_key() for it in rows if it.canonical_grade == "great"}
    result = ev._compare_models(
        a, b, scores, scores, keys, {r.atom_id: 0 for r in rows}
    )
    assert result["fold_wtl_auc_great_vs_keep"] == {
        "wins": 0,
        "ties": 0,
        "losses": 0,
        "unavailable": 1,
    }
    with pytest.raises(ValueError, match="same units"):
        ev._compare_models(
            a, b, scores, scores[:-1], keys, {r.atom_id: 0 for r in rows}
        )


def test_only_comparable_triage_scales_and_known_subjects() -> None:
    rows = [replace(_item(i), surface="label_triage") for i in range(20)]
    rows[0] = replace(
        rows[0], canonical_grade="fix", ordinal_target=None, alias_subject_id="x-y"
    )
    rows[1] = replace(
        rows[1], canonical_grade="drop", ordinal_target=None, primary_entity="X Y"
    )
    scores = engine.B0_Random().predict(rows)
    metrics = ev._compute_slice_metrics(rows, scores)
    assert metrics["fix_at_20"] == metrics["drop_at_20"] == 1
    assert metrics["keep_at_20"] + metrics["great_at_20"] + metrics["dull_at_20"] == 18
    assert metrics["raw_known_subject_slots"] == 2
    assert metrics["unique_subjects_at_20"] == 1
    assert metrics["diverse_slots_at_20"] == 19
    assert metrics["diverse_fill_rate"] == 0.95
    assert metrics["diverse_unique_subjects_filled"] == 1
    for delta in (
        {"surface": "discover"},
        {"surface": "label-outside-test"},
        {"population_regime": "discover_slate"},
        {"surface": "label_fun_choice"},
        {"canonical_grade": "great", "ordinal_target": 0},
    ):
        with pytest.raises(ValueError):
            ev._compute_slice_metrics([replace(rows[0], **delta), *rows[1:]], scores)
    for fn in (ev._brier_score, ev._ece_10bin):
        with pytest.raises(ValueError):
            fn([1, 0], [0.4])
        with pytest.raises(ValueError):
            fn([1, 0], [0.4, 70])


def test_losco_excludes_ineligible_grades_and_all_comparison_exposures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "dev.sqlite"
    conn = init_warehouse(path)
    ids = [f"unit-{i}" for i in range(125)]
    try:
        conn.execute(
            "INSERT INTO catalog_snapshots VALUES('s','2020-01-01T00:00:00Z','',125,0,NULL)"
        )
        conn.executemany(
            """INSERT INTO market_atoms(atom_id,snapshot_id,source,external_id,atom_kind,
            raw_title,canonical_proposition,twin_equivalence_id,entailment_group_id,
            story_cluster_id,cv_fold,book_valid,taste_valid)
            VALUES(?,'s','fixture',?,'binary_market',?,?,?,?,?,?,?,?)""",
            [
                (*([key] * 7), i % 5, i >= 5, not 5 <= i < 10)
                for i, key in enumerate(ids)
            ],
        )
        for i in [*range(25), *range(25, 47, 2)]:
            key = ids[i]
            ordinal = i < 25
            if ordinal:
                grade = "great" if i < 15 else "keep"
                raw, target = ("great", 2) if grade == "great" else ("shareable", 1)
                shown = {"title": key}
            else:
                grade, raw, target = (
                    ("both", "neither", None)
                    if i == 45
                    else ("left", "shareable", None)
                )
                shown = {
                    "kind": "market",
                    "grade_encoding": "raw_db",
                    "left": [key],
                    "left_keys": [key],
                    "right": [ids[i + 1]],
                    "right_keys": [ids[i + 1]],
                }
            conn.execute(
                """INSERT INTO unified_judgments(judgment_uid,grader_id,is_founder,graded_at,
                   as_of_snapshot_id,surface,slate_id,population_regime,judgment_type,
                   target_kind,item_key,atom_ids_json,right_atom_ids_json,shown_text_json,
                   raw_grade,canonical_grade,ordinal_target,story_cluster_id,cv_fold,source_file)
                   VALUES(?,'test',1,'2020-01-02T00:00:00Z','s',?,'fixture','fixture',?,
                          'single_atom',?,?,?,?,?,?,?,?,?,'fixture')""",
                (
                    key,
                    "label_triage" if ordinal else "label_fun_choice",
                    "ordinal_5" if ordinal else "pairwise_pref",
                    key,
                    json.dumps([key]),
                    None if ordinal else json.dumps([ids[i + 1]]),
                    json.dumps(shown),
                    raw,
                    grade,
                    target,
                    key,
                    i % 5,
                ),
            )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(ev, "_model_factories", lambda **kw: [("B0", engine.B0_Random)])
    result = ev.run_losco_89_great_benchmark(path, save_to_db=False)
    assert result["eligible_catalog_size"] == 115
    assert result["preference_endpoints"] == 20
    assert result["n_needles_evaluated"] == 5
    # 15 valid ordinal singles + 20 preference endpoints + 2 non-decisive endpoints.
    assert result["excluded_exposed_or_related"] == 37
    assert result["ungraded_pool_size"] == 78
    assert result["fold_haystack_sizes"] == [79] * 5
    predict = engine.B0_Random.predict
    monkeypatch.setattr(
        engine.B0_Random, "predict", lambda self, held: predict(self, held)[:-1]
    )
    with pytest.raises(ValueError, match="misaligned predictions"):
        ev.run_losco_89_great_benchmark(path, save_to_db=False)


@pytest.mark.parametrize("separate", [True, False])
def test_no_credit_for_between_fold_offsets(tmp_path, monkeypatch, separate):
    rows = [
        replace(
            _item(i),
            canonical_grade="great" if i < 6 else "keep",
            ordinal_target=2 if i < 6 else 1,
            cv_fold=(i // 6 if separate else i % 5),
            p_market=0.5,
        )
        for i in range(30)
    ]
    path = _fixture(tmp_path, monkeypatch, rows)
    result = ev.run_single_cv_benchmark(path, save_to_db=False)
    report = result["models"]["E1_SingleStack"]
    assert result["class_support"]["great_keep_comparable_folds"] == (
        0 if separate else 5
    )
    assert report["fallback_counts"]["great"] == int(separate)
    if separate:
        assert result["status"] == "insufficient_class_support"
        assert not result["comparisons"]
        assert report["within_fold_great_keep_auc"] is None
        for metric in (
            "roc_auc_great_vs_keep",
            "roc_auc_great_vs_all",
            "average_precision_great",
        ):
            assert report["pooled_oof"][metric] is None
    else:
        assert result["status"] == "ok"
        assert report["within_fold_great_keep_auc"] is not None
        assert result["comparisons"]


def test_uniform_source_same_atom_and_complete_roles():
    meta = {
        "tier1_admitted_fields": ["novelty_0_4"],
        "tier1_slot_model": SLOT_MODEL,
        "tier1_slots_abstained": False,
    }
    base = replace(
        _item(1),
        model_version=_VERSION + ":" + SLOT_MODEL,
        extra_json=json.dumps(meta),
        embedding_f32=struct.pack("<768f", *([1.0] * 768)),
        novelty_score=1.0,
    )
    assert ev._prepare_features(None, [base], [], [base])[-1]
    for bad in (
        replace(base, novelty_score=2.0),
        replace(base, embedding_f32=None),
        replace(base, embedding_f32=base.embedding_f32[:16]),
        replace(base, model_version="tier1:unapproved"),
        replace(base, extra_json=json.dumps({**meta, "tier1_slot_model": "other"})),
        replace(
            base, extra_json=json.dumps({**meta, "tier1_admitted_fields": ["novelty"]})
        ),
    ):
        judged, _, catalog, dense = ev._prepare_features(None, [base], [], [bad])
        assert not dense
        assert all(
            x.embedding_f32 is None and x.novelty_score is None
            for x in judged + catalog
        )


def test_losco_refuses_classless_fits_and_integrates_tied_ranks(tmp_path, monkeypatch):
    rows = [
        replace(
            _item(i),
            cv_fold=i // 6,
            canonical_grade="great" if i < 6 else "keep",
            ordinal_target=2 if i < 6 else 1,
        )
        for i in range(30)
    ]
    path = _fixture(tmp_path, monkeypatch, rows)
    catalog = [
        replace(_item(i), item_key=None, ordinal_target=None, canonical_grade=None)
        for i in range(30, 230)
    ]
    monkeypatch.setattr(ev, "fetch_catalog_atoms", lambda conn, **kwargs: catalog)
    result = ev.run_losco_89_great_benchmark(path, save_to_db=False)
    assert result["status"] == "insufficient_class_support"
    assert result["unsupported_target_folds"] == [
        {"fold": 0, "train": {"keep": 24}, "targets": 6}
    ]
    assert not result["models"] and result["n_needles_evaluated"] == 0

    class Constant(engine.B0_Random):
        def predict(self, items):
            return [replace(p, utility_score=0.5) for p in super().predict(items)]

    monkeypatch.setattr(ev, "_model_factories", lambda **kw: [("tie", Constant)])
    for i, row in enumerate(rows):
        row.cv_fold = i % 5
    for seed in (63, 122):
        for i, row in enumerate(rows[:6]):
            row.atom_id = f"n{seed}-{i}"
        result = ev.run_losco_89_great_benchmark(path, save_to_db=False)
        summary = result["models"]["tie"]
        assert summary["cutoff_tied_targets_at_100"] == 6
        assert summary["guaranteed_hits_at_100"] == 0
        assert summary["expected_hits_at_100"] == pytest.approx(200 / 202 + 400 / 201)
        assert summary["enrichment_at_100"] == pytest.approx(1.0)
        assert summary["median_rank"] == 101


@pytest.mark.parametrize("n,k", [(40, 8), (44, 8), (50, 10), (215, 43)])
def test_paired_yield_accounts_for_shared_slots_and_the_grade_tradeoff(n, k):
    labels = {f"private-{i}": "keep" for i in range(n)}
    ids = list(labels)
    labels.update(
        {
            ids[0]: "great",
            ids[1]: "great",
            ids[2]: "fix",
            ids[k]: "great",
            ids[k + 1]: "great",
            ids[k + 2]: "dull",
            ids[k + 3]: "drop",
        }
    )
    revised = ids[:1] + ids[k : k + 4] + ids[5:k] + ids[1:5] + ids[k + 4 :]

    def order(keys):
        return [(x, n - i) for i, x in enumerate(keys)]

    out = ev.paired_yield(labels, {"prior": order(ids), "new": order(revised)})
    assert out["judged_pool_n"] == n
    assert "private-" not in json.dumps(out)
    fifth, twenty = out["comparisons"]
    assert fifth["slots"] == k and twenty["slots"] == 20
    assert fifth["shared_slots"] == k - 4 and fifth["shared"]["great"] == 1
    assert fifth["added"]["great"] == 2 and fifth["removed"]["great"] == 1
    net = fifth["challenger_minus_baseline"]
    assert net == {
        "great": 1,
        "keep": -2,
        "dull": 1,
        "drop": 1,
        "fix": -1,
        "playable": -1,
    }
    assert fifth["score_ties"]["net_bounds"]["playable"] == [-1, -1]
    assert not fifth["score_ties"]["splits_tie"]
    assert (
        fifth["p_more_great_given_frozen_order"]
        == ev.exact_discordant_permutation_test(
            set(revised[:k]),
            set(ids[:k]),
            {i for i, g in labels.items() if g == "great"},
        )["p_value_one_sided"]
    )


def test_tied_order_only_shows_conditional_yield_and_preserves_policy_order():
    labels = {str(i): "great" if i < 20 else "keep" for i in range(40)}
    old = [(k, 1) for k in reversed(labels)]
    new = old[::-1]
    result = ev.paired_yield(labels, {"old": old, "new": new})["comparisons"][1]
    assert result["challenger_minus_baseline"]["great"] == 20
    assert result["score_ties"]["splits_tie"]
    assert result["score_ties"]["net_bounds"]["great"] == [-20, 20]
    # Every item is playable, including under any other resolution of the ties.
    assert result["score_ties"]["net_bounds"]["playable"] == [0, 0]
    old[1] = (old[1][0], 2)
    policy = ev.paired_yield(labels, {"old": old, "new": new})["comparisons"][1]
    assert policy["score_ties"] is None
    assert policy["challenger_minus_baseline"]["great"] == 20


def test_paired_yield_rejects_incomparable_inputs():
    labels = {str(i): "dull" for i in range(19)}
    valid = [(k, 0.5) for k in labels]
    assert len(ev.paired_yield(labels, {"m": valid, "n": valid})["comparisons"]) == 1
    for wrong in (
        valid[:-1],
        valid[:-1] + valid[:1],
        valid[:-1] + [("other", 0.5)],
        valid[:-1] + [("18", float("nan"))],
    ):
        with pytest.raises(ValueError):
            ev.paired_yield(labels, {"m": valid, "n": wrong})
    with pytest.raises(ValueError, match="ordinal"):
        ev.paired_yield(dict(labels, **{"0": "both"}), {"m": valid, "n": valid})


def test_retrieval_fits_once_per_target_fold_and_excludes_its_entire_group(
    tmp_path, monkeypatch
):
    # Two Great targets in one fold share a fit. The final fold has no target.
    rows = [
        replace(
            _item(i),
            canonical_grade="great" if i in {0, 1, 2, 3, 5} else "keep",
            ordinal_target=2 if i in {0, 1, 2, 3, 5} else 1,
        )
        for i in range(10)
    ]
    path = _fixture(tmp_path, monkeypatch, rows)
    background = replace(
        _item(10), item_key=None, ordinal_target=None, canonical_grade=None
    )
    monkeypatch.setattr(ev, "fetch_catalog_atoms", lambda conn, **kw: [background])
    fits = []

    class Spy(engine.B0_Random):
        def fit(self, items, pairs):
            fits.append({it.story_cluster_id for it in items})
            return super().fit(items, pairs)

    monkeypatch.setattr(ev, "_model_factories", lambda **kw: [("spy", Spy)])
    result = ev.run_losco_89_great_benchmark(path, save_to_db=False)
    assert result["folds"]["fold_sizes"] == [2] * 5
    assert result["fold_needle_counts"] == [2, 1, 1, 1, 0]
    assert result["fold_haystack_sizes"] == [3, 2, 2, 2, None]
    assert fits == [
        {it.story_cluster_id for it in rows if it.cv_fold != fold} for fold in range(4)
    ]


def test_single_cv_comparison_is_local_to_the_trained_ranker():
    # Every ordering is identical inside its own fold. Only offsets differ.
    rows = [_item(i) for i in range(150)]
    for i, row in enumerate(rows):
        row.cv_fold = i // 30
        great = i % 30 < (27, 22, 15, 8, 3)[row.cv_fold]
        row.canonical_grade = "great" if great else "keep"
        row.ordinal_target = 2 if great else 1
    keys = {r.effective_key() for r in rows if r.canonical_grade == "great"}
    folds = {r.atom_id: r.cv_fold for r in rows}
    predictions = engine.B0_Random().predict(rows)

    def arm(reverse):
        scores = [
            replace(
                sc,
                utility_score=(4 - i // 30 if reverse else i // 30) / 5
                + (30 - i % 30) / 500,
            )
            for i, sc in enumerate(predictions)
        ]
        stats = [
            dict(
                ev._compute_slice_metrics(rows[j : j + 30], scores[j : j + 30]),
                fold=j // 30,
            )
            for j in range(0, len(rows), 30)
        ]
        return {
            "per_fold": stats,
            "pooled_oof": ev._compute_slice_metrics(rows, scores),
        }, scores

    a, u = arm(True)
    b, v = arm(False)
    assert a["pooled_oof"]["great_at_20"] == 20
    assert b["pooled_oof"]["great_at_20"] == 3
    assert a["per_fold"] == b["per_fold"]
    diff = ev._compare_models(a, b, u, v[::-1], keys, folds)
    assert (
        diff["delta_roc_auc_great_vs_keep"] == diff["delta_roc_auc_great_vs_all"] == 0
    )
    for mode in ("raw", "diverse"):
        actual = diff["exact_test_top20_" + mode]
        assert actual["a_great_per_20"] == actual["b_great_per_20"] == 13.2
        assert actual["p_value_two_sided"] == 1
        assert actual["shared_slots"] == actual["slots_per_arm"] == 100
    with pytest.raises(ValueError):
        ev._compare_models(a, b, u, v, keys, {**folds, rows[0].atom_id: 5})
    a["per_fold"][0]["great_at_20"] -= 1
    with pytest.raises(ValueError):
        ev._compare_models(a, b, u, v, keys, folds)


def test_exact_single_fold_convolution_against_every_allocation():
    from itertools import combinations, product

    # Unequal discordant counts and different base rates. Condition within fold.
    sets = [({"a", "b", "z"}, {"c", "d", "z"}), ({"w", "x", "y"}, {"k", "l", "m"})]
    great = set("azwxykl")
    result = ev._stratified_discordance(sets, great)
    draws = [
        sum(len(set(s) & great) for s in draw)
        for draw in product(*(combinations(sorted(a ^ b), len(a - b)) for a, b in sets))
    ]
    observed = sum(len((a - b) & great) for a, b in sets)
    mean = sum(draws) / len(draws)
    assert result["p_value_one_sided"] == sum(d >= observed for d in draws) / len(draws)
    assert result["p_value_two_sided"] == sum(
        abs(d - mean) >= abs(observed - mean) for d in draws
    ) / len(draws)
    assert result["shared_great"] == 1
    pooled = ev.exact_discordant_permutation_test(
        set.union(*(a for a, _ in sets)), set.union(*(b for _, b in sets)), great
    )
    assert result["p_value_one_sided"] != pooled["p_value_one_sided"]
    with pytest.raises(ValueError):
        ev._stratified_discordance([sets[0], sets[0]], great)
