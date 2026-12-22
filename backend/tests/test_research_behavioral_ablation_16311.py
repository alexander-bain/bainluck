"""#16311 Phase 2: read-only behavioral export and the E1 ablation, on synthetic data only."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from math import comb
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.research_loop import behavioral_ablation as ba
from tools.research_loop import behavioral_export as bx
from tools.research_loop import single_engine as engine
from tools.research_loop.schema import init_warehouse

AS_OF = datetime(2026, 1, 15, tzinfo=UTC)
GRADES = ("great", "keep", "keep", "dull", "dull")
ORDINAL = {"great": 2, "keep": 1, "dull": 0}


def _item(i: int, grade: str, *, sealed: int = 0) -> engine.MarketItem:
    name = f"synthetic proposition {i:04d} alpha{i}"
    return engine.MarketItem(
        atom_id=f"atom-{i}",
        item_key=f"key-{i}",
        raw_title=name,
        canonical_proposition=name,
        story_cluster_id=f"story-{i}",
        cv_fold=i % 5,
        is_sealed_eval=sealed,
        canonical_grade=grade,
        ordinal_target=ORDINAL[grade],
    )


def _world(n: int = 400):
    items = [_item(i, GRADES[(i // 5) % 5]) for i in range(n)]  # every fold sees every grade
    return items, {it.atom_id: str(10_000 + i) for i, it in enumerate(items)}


def _export(cards=None, discover=None, edges=None, *, frozen_cards: bool = True) -> bx.BehavioralExport:
    return bx.BehavioralExport(
        as_of="2026-01-15 00:00:00+00",
        excluded_access_levels=bx.DEFAULT_EXCLUDED_ACCESS_LEVELS,
        cards=cards or {},
        discover=discover or {},
        arena_edges=edges or [],
        cards_status="frozen_snapshot" if frozen_cards else "withheld_unfrozen",
        cards_frozen_at="2026-01-15 00:00:00+00" if frozen_cards else None,
    )


def _card(up: int, down: int, not_interesting: int = 0) -> dict[str, int]:
    return {"up": up, "down": down, "unknown_subject": 0, "too_hard": 0,
            "too_obvious": 0, "confusing": 0, "not_interesting": not_interesting}


def _disc(likes: int, dismisses: int, impressions: int) -> dict[str, int]:
    return {"impressions": impressions, "detail_clicks": 0,
            "dismiss_readers": dismisses, "active_like_readers": likes}


def _signal_export(items, by_atom, *, informative: bool) -> bx.BehavioralExport:
    cards, discover = {}, {}
    for i, it in enumerate(items):
        market = by_atom[it.atom_id]
        # The null world varies behavior inside every fold (fold = i % 5) by a
        # pattern independent of grade (grade = i // 5 % 5): (i // 25) % 5.
        good = it.canonical_grade == "great" if informative else (i // 25) % 5 == 0
        bad = it.canonical_grade == "dull" if informative else (i // 25) % 5 in (1, 2)
        if good:
            cards[market] = _card(40, 2)
            discover[market] = _disc(30, 1, 200)
        elif bad:
            cards[market] = _card(3, 40, not_interesting=20)
            discover[market] = _disc(1, 40, 200)
        else:
            cards[market] = _card(15, 15)
    return _export(cards, discover)


def _profiles(export, sealed=frozenset()):
    profiles, _ = ba.build_profiles(export, sealed_market_ids=set(sealed))
    return profiles


# ---------------------------------------------------------------------------
# Ablation
# ---------------------------------------------------------------------------


def test_planted_behavioral_signal_beats_an_uninformative_base() -> None:
    items, by_atom = _world()
    report = ba.run_ablation(
        items, [], market_by_atom=by_atom,
        profiles=_profiles(_signal_export(items, by_atom, informative=True)),
        base_factory=engine.B0_Random,
    )
    assert report["status"] == "MEASURED"
    assert report["live_ranking_change"] == "none"
    cmp = report["comparison"]
    assert cmp["delta_great_at_20"] > 0
    assert cmp["delta_dull_at_20"] < 0
    assert cmp["mean_delta_roc_auc_great_vs_keep"] > 0
    assert cmp["exact_discordant_test"]["p_value_one_sided"] < 0.05
    assert report["verdict"] == "behavioral_beats_e1_offline"


def test_planted_harmful_signal_is_reported_as_worse() -> None:
    items, by_atom = _world()
    flipped = [
        replace(it, canonical_grade=g, ordinal_target=ORDINAL[g])
        for it, g in zip(items, ({"great": "dull", "dull": "great"}.get(
            it.canonical_grade, it.canonical_grade) for it in items))
    ]
    # Behavior favours the items now labelled Dull.
    report = ba.run_ablation(
        flipped, [], market_by_atom=by_atom,
        profiles=_profiles(_signal_export(items, by_atom, informative=True)),
        base_factory=engine.B0_Random,
    )
    assert report["comparison"]["delta_great_at_20"] < 0
    assert report["verdict"] == "behavioral_worse_than_e1_offline"


def test_more_great_bought_with_more_dull_is_not_a_win() -> None:
    items, by_atom = _world()
    cards, discover = {}, {}
    for it in items:
        market = by_atom[it.atom_id]
        if it.canonical_grade == "keep":
            cards[market], discover[market] = _card(3, 40, not_interesting=20), _disc(1, 40, 200)
        else:  # Great and Dull both look loved.
            cards[market], discover[market] = _card(40, 2), _disc(30, 1, 200)
    report = ba.run_ablation(
        items, [], market_by_atom=by_atom, profiles=_profiles(_export(cards, discover)),
        base_factory=engine.B0_Random,
    )
    cmp = report["comparison"]
    assert cmp["delta_great_at_20"] > 0 and cmp["delta_dull_at_20"] > 0
    assert cmp["exact_discordant_test"]["p_value_one_sided"] < 0.05
    assert report["verdict"] == "mixed_more_great_and_more_dull_offline"


def test_grade_independent_behavior_claims_nothing() -> None:
    items, by_atom = _world()
    report = ba.run_ablation(
        items, [], market_by_atom=by_atom,
        profiles=_profiles(_signal_export(items, by_atom, informative=False)),
        base_factory=engine.B0_Random,
    )
    assert report["status"] == "MEASURED"
    # Not vacuous: the adjustment really reorders every fold's top 20.
    assert all(r["top_slots_reordered"] > 0 for r in report["per_fold"])
    assert report["verdict"] == "no_detectable_difference"


def test_thin_coverage_withholds_every_delta() -> None:
    items, by_atom = _world()
    full = _signal_export(items, by_atom, informative=True)
    keep = sorted(full.cards)[:30]
    thin = _export({m: full.cards[m] for m in keep}, {m: full.discover[m] for m in keep if m in full.discover})
    report = ba.run_ablation(
        items, [], market_by_atom=by_atom, profiles=_profiles(thin), base_factory=engine.B0_Random
    )
    assert report["status"] == "UNDERPOWERED"
    assert report["comparison"] is None and report["verdict"] is None
    assert report["coverage"]["covered_items"] == 30


def test_held_out_labels_never_reach_the_adjustment() -> None:
    """Relabelling every item leaves both arms' orders unchanged; only the scoring moves."""
    items, by_atom = _world()
    profiles = _profiles(_signal_export(items, by_atom, informative=True))
    relabelled = [
        replace(it, canonical_grade=GRADES[(i // 5 + 2) % 5], ordinal_target=ORDINAL[GRADES[(i // 5 + 2) % 5]])
        for i, it in enumerate(items)
    ]
    a = ba.run_ablation(items, [], market_by_atom=by_atom, profiles=profiles, base_factory=engine.B0_Random)
    b = ba.run_ablation(relabelled, [], market_by_atom=by_atom, profiles=profiles, base_factory=engine.B0_Random)
    assert [r["top_slots_reordered"] for r in a["per_fold"]] == [
        r["top_slots_reordered"] for r in b["per_fold"]
    ]
    held = items[:25]
    control = engine.B0_Random().predict(held)
    blind = [ba.ev._blind_item(it) for it in held]
    assert ba._adjust(control, held, by_atom, profiles, 0.15) == ba._adjust(
        control, blind, by_atom, profiles, 0.15
    )


def test_sealed_records_are_refused() -> None:
    items, by_atom = _world()
    items[3] = replace(items[3], is_sealed_eval=1, cv_fold=None)
    with pytest.raises(ValueError):
        ba.run_ablation(items, [], market_by_atom=by_atom, profiles={}, base_factory=engine.B0_Random)


def test_sealed_evidence_is_dropped_before_bradley_terry() -> None:
    dev = [{"item_a": "1", "item_b": "2", "outcome": "a_better", "weight": 3},
           {"item_a": "2", "item_b": "3", "outcome": "a_better", "weight": 2}]
    sealed_edges = [{"item_a": "9", "item_b": "1", "outcome": "a_better", "weight": 50},
                    {"item_a": "3", "item_b": "9", "outcome": "b_better", "weight": 50}]
    clean = _profiles(_export(edges=dev))
    mixed, dropped = ba.build_profiles(
        _export(cards={"9": _card(50, 0)}, discover={"9": _disc(9, 0, 50)}, edges=dev + sealed_edges),
        sealed_market_ids={"9"},
    )
    assert mixed == clean
    assert "9" not in mixed
    assert dropped == {
        "sealed_card_markets": 1,
        "sealed_discover_markets": 1,
        "sealed_arena_duels": 100,
        "unfrozen_card_markets": 0,
    }
    # Without the seal the sealed market's duels do move a development score.
    assert _profiles(_export(edges=dev + sealed_edges))["1"] != clean["1"]


def test_warehouse_run_reads_market_ids_and_seals(tmp_path: Path, monkeypatch) -> None:
    items, by_atom = _world(200)
    path = tmp_path / "dev.sqlite"
    init_warehouse(path).close()
    conn = sqlite3.connect(path)
    rows = [(it.atom_id, "snap", int(by_atom[it.atom_id]), 0) for it in items]
    rows.append(("sealed-atom", "vault", 77, 1))
    conn.executemany(
        "INSERT INTO market_atoms (atom_id, snapshot_id, market_id, source, external_id, atom_kind,"
        " raw_title, canonical_proposition, twin_equivalence_id, entailment_group_id,"
        " story_cluster_id, is_sealed_eval)"
        " VALUES (?, ?, ?, 'kalshi', ?, 'binary_market', 't', 't', '', '', 's', ?)",
        [(a, s, m, a, sealed) for a, s, m, sealed in rows],
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(
        ba, "load_training_dataset",
        lambda conn, include_sealed, grader_id: {"items": items, "pairs": [], "stats": {}},
    )
    export = _signal_export(items, by_atom, informative=True)
    export.arena_edges = [{"item_a": "77", "item_b": by_atom["atom-0"], "outcome": "a_better", "weight": 5}]
    report = ba.run_from_warehouse(path, export, base_factory=engine.B0_Random)
    assert report["sealed_evidence_dropped"]["sealed_arena_duels"] == 5
    assert report["coverage"]["covered_items"] == 200
    assert report["coverage"]["unmapped_items"] == 0
    assert report["export_cards_status"] == "frozen_snapshot"
    text = json.dumps(report)
    assert "atom-" not in text and "key-" not in text and "10000" not in text


def test_legacy_unfrozen_export_withholds_cards_preserves_other_streams_and_frozen_control_restores(
    tmp_path: Path,
) -> None:
    """Checker #16340 retest (7960894232): legacy behavioral_export_v1 without frozen_at."""
    items, by_atom = _world(200)
    path = tmp_path / "two_grader.sqlite"
    init_warehouse(path).close()
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO catalog_snapshots (snapshot_id, exported_at, source_db_sha256,"
        " total_markets, total_outcomes, notes)"
        " VALUES ('snap', '2026-01-14T00:00:00+00:00', 'sha', ?, 0, 'synthetic')",
        (len(items),),
    )
    conn.executemany(
        "INSERT INTO market_atoms (atom_id, snapshot_id, market_id, source, external_id, atom_kind,"
        " raw_title, canonical_proposition, event_linked, book_valid, taste_valid,"
        " twin_equivalence_id, entailment_group_id, story_cluster_id, cv_fold, is_sealed_eval)"
        " VALUES (?, 'snap', ?, 'kalshi', ?, 'binary_market', ?, ?, 0, 1, 1, '', '', ?, ?, 0)",
        [
            (
                it.atom_id, int(by_atom[it.atom_id]), it.atom_id,
                it.raw_title, it.canonical_proposition, it.story_cluster_id, it.cv_fold,
            )
            for it in items
        ],
    )
    judgments = []
    for grader in ("grader-one", "grader-two"):
        for it in items:
            judgments.append((
                f"{grader}-{it.atom_id}", grader, 1, "2026-01-14T12:00:00+00:00", "snap",
                "label_triage", "slate-1", "dev", "ordinal_5", "single_atom", it.atom_id,
                json.dumps([it.atom_id]), None, json.dumps([int(by_atom[it.atom_id])]),
                json.dumps({"title": it.raw_title}), None,
                it.canonical_grade, it.canonical_grade, it.ordinal_target,
                0, 0, None, 0, None, 1.0, it.story_cluster_id, it.cv_fold, 0, 1, "synthetic.json",
            ))
    conn.executemany(
        "INSERT INTO unified_judgments ("
        "judgment_uid, grader_id, is_founder, graded_at, as_of_snapshot_id, surface, slate_id,"
        " population_regime, judgment_type, target_kind, item_key, atom_ids_json,"
        " right_atom_ids_json, market_ids_json, shown_text_json, shown_wording_style,"
        " raw_grade, canonical_grade, ordinal_target, playable_if_fixed, unsuitable, failure_tag,"
        " is_repeat_swap, sampling_propensity, sample_weight, story_cluster_id, cv_fold,"
        " is_sealed_eval, retrospective_cv_only, source_file)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        judgments,
    )
    conn.commit()
    conn.close()

    legacy_cards = {by_atom[it.atom_id]: _card(40, 2) for it in items}
    # Exact 42cfa4a00c behavioral_export_v1 shape (no cards_status / cards_frozen_at keys).
    legacy_payload = {
        "schema": bx.EXPORT_SCHEMA,
        "as_of": "2026-01-15 00:00:00+00",
        "excluded_access_levels": list(bx.DEFAULT_EXCLUDED_ACCESS_LEVELS),
        "cards": legacy_cards,
        "discover": {},
        "arena_edges": [],
        "exclusions": {"cards": {}, "discover": {}, "arena": {}},
    }
    loaded_legacy = bx.BehavioralExport.from_json(legacy_payload)
    assert loaded_legacy.cards == {}
    assert loaded_legacy.cards_status == "withheld_unfrozen"
    assert loaded_legacy.cards_frozen_at is None
    assert loaded_legacy.exclusions["cards"]["withheld_unfrozen_card_votes"] == 200 * 42

    # Mixed-grader guard still rejects omitted grader_id.
    with pytest.raises(ValueError):
        ba.run_from_warehouse(path, loaded_legacy, base_factory=engine.B0_Random)

    for grader in ("grader-one", "grader-two"):
        rep = ba.run_from_warehouse(
            path, loaded_legacy, grader_id=grader, base_factory=engine.B0_Random
        )
        assert rep["status"] == "UNDERPOWERED"
        assert rep["coverage"]["covered_items"] == 0
        assert rep["export_cards_status"] == "withheld_unfrozen"
        assert rep["export_cards_frozen_at"] is None

    # Direct in-memory unfrozen BehavioralExport (bypassing from_json) also withholds cards.
    in_memory_unfrozen = _export(cards=legacy_cards, frozen_cards=False)
    prof_mem, dropped_mem = ba.build_profiles(in_memory_unfrozen, sealed_market_ids=set())
    assert prof_mem == {}
    assert dropped_mem["unfrozen_card_markets"] == 200
    rep_mem = ba.run_from_warehouse(
        path, in_memory_unfrozen, grader_id="grader-one", base_factory=engine.B0_Random
    )
    assert rep_mem["status"] == "UNDERPOWERED"
    assert rep_mem["coverage"]["covered_items"] == 0
    assert rep_mem["export_cards_status"] == "withheld_unfrozen"

    # Independent eligible streams survive even when legacy card totals are withheld.
    mixed_legacy = {
        **legacy_payload,
        "discover": {by_atom["atom-0"]: _disc(5, 0, 20)},
        "arena_edges": [{"item_a": by_atom["atom-1"], "item_b": by_atom["atom-2"], "outcome": "a_better", "weight": 2}],
    }
    loaded_mixed = bx.BehavioralExport.from_json(mixed_legacy)
    assert loaded_mixed.cards == {}
    assert loaded_mixed.discover == mixed_legacy["discover"]
    assert loaded_mixed.arena_edges == mixed_legacy["arena_edges"]
    mixed_profiles, _ = ba.build_profiles(loaded_mixed, sealed_market_ids=set())
    assert set(mixed_profiles) == {by_atom["atom-0"], by_atom["atom-1"], by_atom["atom-2"]}

    # Valid frozen control restores all 200 markets.
    frozen_payload = {
        **legacy_payload,
        "cards_status": "frozen_snapshot",
        "cards_frozen_at": "2026-01-15 00:00:00+00",
    }
    loaded_frozen = bx.BehavioralExport.from_json(frozen_payload)
    rep_frozen = ba.run_from_warehouse(
        path, loaded_frozen, grader_id="grader-one", base_factory=engine.B0_Random
    )
    assert rep_frozen["status"] == "MEASURED"
    assert rep_frozen["coverage"]["covered_items"] == 200
    assert rep_frozen["export_cards_status"] == "frozen_snapshot"
    assert rep_frozen["export_cards_frozen_at"] == "2026-01-15 00:00:00+00"

    # Post-cutoff frozen_snapshot claim is rejected outright.
    with pytest.raises(ValueError):
        bx.BehavioralExport.from_json({
            **legacy_payload,
            "cards_status": "frozen_snapshot",
            "cards_frozen_at": "2026-01-16 00:00:00+00",
        })
    with pytest.raises(ValueError):
        bx.BehavioralExport.from_json({
            **legacy_payload,
            "cards_status": "frozen_snapshot",
            "cards_frozen_at": None,
        })


# ---------------------------------------------------------------------------
# Exporter
# ---------------------------------------------------------------------------


class _FixedBlindScores(engine.BaseRanker):
    """Use only the synthetic index so training-set size cannot move another fold."""

    def fit(self, train_items, pairwise_pairs=None):
        return self

    def predict(self, items):
        scores = []
        for it in items:
            assert it.canonical_grade is None and it.ordinal_target is None
            index = int(it.atom_id.removeprefix("atom-"))
            scores.append(
                engine.ScoreOutput(
                    atom_id=it.atom_id,
                    item_key=it.effective_key(),
                    utility_score=0.5 + 0.00001 * index,
                    p_playable=0.5,
                    p_great_given_playable=0.5,
                    p_great=0.25,
                    predicted_grade="keep",
                    blind_spot_score=0.0,
                )
            )
        return scores


def _tradeoff_runs(base_factory):
    items, by_atom = _world(400)
    cards, discover = {}, {}
    for it in items:
        market = by_atom[it.atom_id]
        if it.canonical_grade == "keep":
            cards[market], discover[market] = _card(3, 40, not_interesting=20), _disc(1, 40, 200)
        else:
            cards[market], discover[market] = _card(40, 2), _disc(30, 1, 200)
    profiles = _profiles(_export(cards, discover))

    def _trim_fold4(limit: int):
        kept = []
        fold4_seen = 0
        for it in items:
            if it.cv_fold == 4:
                if fold4_seen >= limit:
                    continue
                fold4_seen += 1
            kept.append(it)
        return kept

    return tuple(
        ba.run_ablation(
            _trim_fold4(limit), [], market_by_atom=by_atom, profiles=profiles, base_factory=base_factory
        )
        for limit in (20, 19)
    )


def test_short_fold_never_turns_more_great_and_more_dull_tradeoff_into_a_win() -> None:
    """Only the final fold changes eligibility. It contributes no changed slots at 20."""
    full, short = _tradeoff_runs(_FixedBlindScores)
    assert full["per_fold"][:4] == short["per_fold"][:4]
    for report, folds in ((full, 5), (short, 4)):
        comparison = report["comparison"]
        assert comparison["eligible_top_k_folds"] == folds
        assert comparison["eligible_top_k_slots"] == 20 * folds
        assert [r["included_in_top_k"] for r in report["per_fold"]] == [True] * 4 + [folds == 5]
        assert comparison["delta_great_at_20"] == 8
        assert comparison["delta_dull_at_20"] == 24
        # All eight discordant Greats landed in one arm of 32 slots.
        exact = comparison["exact_discordant_test"]
        assert exact["slots_per_arm"] == 20 * folds
        assert exact["discordant_a"] == exact["discordant_b"] == 32
        assert exact["p_value_one_sided"] == pytest.approx(comb(32, 8) / comb(64, 8))
        assert report["verdict"] == "mixed_more_great_and_more_dull_offline"


def test_refitted_tradeoff_never_claims_a_win() -> None:
    """Removing a training row can change the other folds' fitted order and significance."""
    full, short = _tradeoff_runs(engine.E1_SingleStack)
    for report, folds in ((full, 5), (short, 4)):
        comparison = report["comparison"]
        assert comparison["eligible_top_k_folds"] == folds
        assert comparison["eligible_top_k_slots"] == 20 * folds
        assert comparison["delta_great_at_20"] > 0
        assert comparison["delta_dull_at_20"] > 0
        if comparison["exact_discordant_test"]["p_value_one_sided"] < ba.AblationConfig().alpha:
            assert report["verdict"] == "mixed_more_great_and_more_dull_offline"
        else:
            assert report["verdict"] == "no_detectable_difference"


def test_missing_dull_change_withholds_win(monkeypatch) -> None:
    items, by_atom = _world()
    orig_metrics = ba.ev._compute_slice_metrics

    def _drop_dull(held, scores, *, k):
        res = orig_metrics(held, scores, k=k)
        return {**res, "dull_at_20": None} if held and held[0].cv_fold == 0 else res

    monkeypatch.setattr(ba.ev, "_compute_slice_metrics", _drop_dull)
    report = ba.run_ablation(
        items, [], market_by_atom=by_atom,
        profiles=_profiles(_signal_export(items, by_atom, informative=True)),
        base_factory=engine.B0_Random,
    )
    assert report["comparison"]["eligible_top_k_folds"] == 4
    assert report["comparison"]["eligible_top_k_slots"] == 80
    assert report["verdict"] != "no_full_top_k_folds"


def test_read_only_program_shape() -> None:
    program = bx.psql_program(AS_OF, bx.DEFAULT_EXCLUDED_ACCESS_LEVELS)
    lines = program.strip().splitlines()
    assert lines[1] == "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;"
    assert lines[-1] == "ROLLBACK;"
    assert program.count("\\copy (") == 2
    assert "guess_card_ratings" not in program
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|ALTER|DROP|CREATE|GRANT)\b", program, re.IGNORECASE)
    for forbidden in ("email", "item_name", "session_id", "card_a_title", "note"):
        assert forbidden not in program
    assert "provenance" in program and "'2026-01-15 00:00:00+00'" in program

    freeze_program = bx.card_freeze_psql_program(AS_OF, bx.DEFAULT_EXCLUDED_ACCESS_LEVELS)
    flines = freeze_program.strip().splitlines()
    assert flines[1] == "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;"
    assert flines[-1] == "ROLLBACK;"
    assert freeze_program.count("\\copy (") == 1
    assert "guess_card_ratings" in freeze_program
    assert "updated_at < TIMESTAMPTZ '2026-01-15 00:00:00+00'" in freeze_program
    assert "created_at >= TIMESTAMPTZ '2026-01-15 00:00:00+00'" in freeze_program
    assert not re.search(
        r"\b(INSERT|UPDATE|DELETE|TRUNCATE|ALTER|DROP|CREATE|GRANT)\b", freeze_program, re.IGNORECASE
    )


def test_exporter_rejects_unsafe_parameters() -> None:
    with pytest.raises(ValueError):
        bx.psql_program(datetime(2026, 1, 15), ("owner",))
    for levels in ((), ("owner'; DROP TABLE users; --",), ("superuser",)):
        with pytest.raises(ValueError):
            bx.psql_program(AS_OF, levels)
    shifted = bx.psql_program(datetime(2026, 1, 14, 16, tzinfo=timezone(timedelta(hours=-8))), ("owner",))
    assert "'2026-01-15 00:00:00+00'" in shifted


def test_card_thumbs_subtract_graders_and_never_guess_a_market() -> None:
    rows = [
        {"card_id": "srv-5", "market_id": "101", "card_up": "10", "card_down": "6",
         "down_not_interesting": "4", "down_confusing": "2",
         "grader_up": "3", "grader_down": "2", "grader_down_not_interesting": "2"},
        {"card_id": "srv-6", "market_id": "101", "card_up": "1", "card_down": "0"},
        {"card_id": "daily-7", "market_id": "", "card_up": "9", "card_down": "1"},
        {"card_id": "srv-8", "market_id": "", "card_up": "2", "card_down": "2"},
    ]
    cards, excluded = bx.fold_card_rows(rows)
    assert cards == {"101": {"up": 8, "down": 4, "unknown_subject": 0, "too_hard": 0,
                             "too_obvious": 0, "confusing": 2, "not_interesting": 2}}
    assert excluded == {"grader_votes": 5, "unmapped_card_votes": 14}


def test_discover_keeps_only_user_provenance_from_readers() -> None:
    def row(provenance, by_grader, market="200", n=1):
        return {"market_id": market, "provenance": provenance, "by_grader": by_grader,
                "impressions": str(10 * n), "detail_clicks": "1",
                "dismiss_readers": "1", "active_like_readers": str(n)}

    discover, excluded = bx.fold_discover_rows([
        row("user", "f", n=2), row("user", "t"), row("unknown", "f"), row("warmer", "f"),
        row("play", "f"), row("user", "f", market="bundle-1"),
    ])
    assert discover == {"200": {"impressions": 20, "detail_clicks": 1,
                                "dismiss_readers": 1, "active_like_readers": 2}}
    assert set(excluded) == {"grader_rows", "provenance_unknown", "provenance_warmer",
                             "provenance_play", "non_market_rows"}


def test_arena_drops_checks_graders_fixtures_and_unattributed_duels() -> None:
    def row(**kw):
        base = {"card_a": "1", "card_b": "2", "verdict": "a_better", "is_check": "false",
                "expert": "f", "has_player": "t", "by_grader": "f",
                "a_is_market": "t", "b_is_market": "t", "n": "4"}
        return {**base, **kw}

    edges, excluded = bx.fold_arena_rows([
        row(), row(verdict="both_dull", n="1"),
        row(is_check="true"), row(expert="t"), row(by_grader="t"), row(has_player="f"),
        row(card_b="900001", b_is_market="f"), row(verdict="tie"), row(card_b="1"),
    ])
    assert edges == [
        {"item_a": "1", "item_b": "2", "outcome": "a_better", "weight": 4},
        {"item_a": "1", "item_b": "2", "outcome": "both_dull", "weight": 1},
    ]
    assert excluded == {"attention_checks": 4, "grader_duels": 8, "unattributed_duels": 4,
                        "non_market_cards": 4, "malformed_duels": 8}


def test_card_cutoff_requires_frozen_snapshot_and_blocks_post_cutoff_prior_day_mutations() -> None:
    """Checker #16340 case 2: Jan 9 bucket mutated at Jan 10 00:01 AM PT."""
    cutoff = datetime(2026, 1, 10, 0, 0, 0, tzinfo=timezone(timedelta(hours=-8)))
    after_cutoff = cutoff + timedelta(minutes=1)

    pre_cutoff_row = {
        "day_pt": "2026-01-09",
        "card_id": "srv-5",
        "market_id": "101",
        "updated_at": "2026-01-09T23:55:00-08:00",
        "card_up": "2",
        "card_down": "1",
        "down_confusing": "0",
        "grader_up": "1",
        "grader_down": "0",
    }
    post_cutoff_mutated_row = {
        **pre_cutoff_row,
        "updated_at": "2026-01-10T00:01:00-08:00",
        "card_up": "3",
        "down_confusing": "1",
    }

    # Unfrozen live rows are withheld completely before and after 12:01 AM PT.
    unfrozen_before = bx.fold_export([pre_cutoff_row], [], [], as_of=cutoff)
    unfrozen_after = bx.fold_export([post_cutoff_mutated_row], [], [], as_of=cutoff)
    assert unfrozen_before.cards == {} and unfrozen_before.cards_status == "withheld_unfrozen"
    assert unfrozen_after.cards == {} and unfrozen_after.cards_status == "withheld_unfrozen"
    assert unfrozen_after.exclusions["cards"] == {"withheld_unfrozen_card_votes": 4}

    # Frozen at cutoff preserves exact pre-cutoff state (1 up, 1 down, 0 late reason).
    frozen = bx.fold_export([pre_cutoff_row], [], [], as_of=cutoff, cards_frozen_at=cutoff)
    assert frozen.cards_status == "frozen_snapshot"
    assert frozen.cards == {
        "101": {
            "up": 1, "down": 1, "unknown_subject": 0, "too_hard": 0,
            "too_obvious": 0, "confusing": 0, "not_interesting": 0,
        }
    }

    # A mutated row stamped at 12:01 AM PT is excluded at the Jan 10 midnight PT cutoff.
    leaked_attempt, ex = bx.fold_card_rows([post_cutoff_mutated_row], as_of=cutoff)
    assert leaked_attempt == {}
    assert ex == {"post_cutoff_or_unverifiable_card_votes": 4}

    # A snapshot stamped after cutoff is rejected outright.
    with pytest.raises(ValueError):
        bx.fold_export([post_cutoff_mutated_row], [], [], as_of=cutoff, cards_frozen_at=after_cutoff)

    # Snapshot round-trip validates schema and timezone-aware frozen_at.
    snap = bx.CardRatingsSnapshot(
        frozen_at=bx._as_of_literal(cutoff),
        excluded_access_levels=bx.DEFAULT_EXCLUDED_ACCESS_LEVELS,
        rows=[pre_cutoff_row],
    )
    assert bx.CardRatingsSnapshot.from_json(json.loads(json.dumps(snap.to_json()))) == snap


def test_discover_excluded_events_never_erase_valid_reader_like() -> None:
    """Checker #16340 case 3: unknown-provenance or grader events cannot shadow a user like."""
    sql = bx.discover_sql(AS_OF, bx.DEFAULT_EXCLUDED_ACCESS_LEVELS)
    # The eligibility predicate must live inside latest_like BEFORE DISTINCT ON.
    latest_section = sql.split("latest_like AS (", 1)[1].split("likes AS (", 1)[0]
    assert "provenance = 'user'" in latest_section
    assert "NOT by_grader" in latest_section

    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, access_level TEXT);
        CREATE TABLE discover_interactions (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            item_type TEXT,
            item_id TEXT,
            action TEXT,
            created_at TEXT,
            provenance TEXT
        );
        INSERT INTO users VALUES (1, 'reader'), (2, 'admin');
        """
    )

    def _active_likes(events: list[tuple]) -> int:
        conn.execute("DELETE FROM discover_interactions")
        conn.executemany(
            "INSERT INTO discover_interactions VALUES (?, ?, 'futures', '200', ?, ?, ?)",
            events,
        )
        # SQLite equivalent of discover_sql's base + latest_like + likes CTEs.
        row = conn.execute(
            """
            WITH base AS (
              SELECT d.id, d.user_id, d.item_id, d.action, d.created_at,
                     COALESCE(d.provenance, 'unknown') AS provenance,
                     CASE WHEN u.id IS NOT NULL THEN 1 ELSE 0 END AS by_grader
                FROM discover_interactions d
                LEFT JOIN users u ON u.id = d.user_id AND u.access_level IN ('labeler','admin','owner')
               WHERE d.item_type = 'futures'
                 AND d.created_at < '2026-01-15T00:00:00+00:00'
            ),
            eligible_likes AS (
              SELECT *
                FROM base
               WHERE action IN ('like', 'like_undo')
                 AND user_id IS NOT NULL
                 AND provenance = 'user'
                 AND by_grader = 0
            ),
            latest_like AS (
              SELECT e.item_id, e.action
                FROM eligible_likes e
               WHERE NOT EXISTS (
                 SELECT 1 FROM eligible_likes e2
                  WHERE e2.user_id = e.user_id AND e2.item_id = e.item_id
                    AND (e2.created_at > e.created_at OR (e2.created_at = e.created_at AND e2.id > e.id))
               )
            )
            SELECT count(*) FROM latest_like WHERE action = 'like'
            """
        ).fetchone()
        return int(row[0])

    t1 = "2026-01-14T10:00:00+00:00"
    t2 = "2026-01-14T11:00:00+00:00"
    t_at_cutoff = "2026-01-15T00:00:00+00:00"
    assert _active_likes([(1, 1, "like", t1, "user")]) == 1
    assert _active_likes([(1, 1, "like", t1, "user"), (2, 1, "like", t2, "unknown")]) == 1
    assert _active_likes([(1, 1, "like", t1, "user"), (2, 1, "like_undo", t2, "unknown")]) == 1
    assert _active_likes([(1, 1, "like", t1, "user"), (2, 1, "like_undo", t_at_cutoff, "user")]) == 1
    assert _active_likes([(1, 1, "like", t1, "user"), (2, 1, "like_undo", t2, "user")]) == 0
    # Excluded grader undo never removes a reader's valid like.
    assert _active_likes([(1, 1, "like", t1, "user"), (2, 2, "like_undo", t2, "user")]) == 1
    conn.close()

    # Exclusion accounting tracks excluded_like_events on non-user rows.
    discover, excluded = bx.fold_discover_rows([
        {"market_id": "200", "provenance": "unknown", "by_grader": "f",
         "impressions": "0", "detail_clicks": "0", "dismiss_readers": "0",
         "active_like_readers": "0", "excluded_like_events": "2"},
    ])
    assert discover == {}
    assert excluded == {"provenance_unknown": 2}


def test_export_round_trips_and_its_receipt_names_no_market() -> None:
    export = bx.fold_export(
        [{
            "day_pt": "2026-01-14",
            "card_id": "srv-5",
            "market_id": "4242",
            "updated_at": "2026-01-14T23:00:00+00:00",
            "card_up": "3",
            "card_down": "1",
        }],
        [{"market_id": "4243", "provenance": "user", "by_grader": "f", "impressions": "9",
          "detail_clicks": "0", "dismiss_readers": "0", "active_like_readers": "1"}],
        [{"card_a": "4242", "card_b": "4244", "verdict": "b_better", "is_check": "false",
          "expert": "f", "has_player": "t", "by_grader": "f", "a_is_market": "t",
          "b_is_market": "t", "n": "2"}],
        as_of=AS_OF,
        cards_frozen_at=AS_OF,
    )
    assert bx.BehavioralExport.from_json(json.loads(json.dumps(export.to_json()))) == export
    receipt = json.dumps(bx.summarize(export))
    assert "4242" not in receipt and "4243" not in receipt and "4244" not in receipt
    assert bx.summarize(export)["arena_duels"] == 2
    assert bx.summarize(export)["cards_status"] == "frozen_snapshot"
    with pytest.raises(ValueError):
        bx.BehavioralExport.from_json({**export.to_json(), "schema": "other"})


EXPORT_READS = {
    "guess_card_ratings": (
        "day_pt", "card_id", "updated_at", "card_up", "card_down", *(f"down_{r}" for r in bx.DOWN_REASONS)
    ),
    "guess_card_user_ratings": ("user_id", "day_pt", "card_id", "target", "vote", "reason", "created_at"),
    "guess_rodeo_cards": ("id", "market_id"),
    "discover_interactions": ("id", "user_id", "item_type", "item_id", "action", "created_at", "provenance"),
    "ranking_grades": ("surface", "expert", "graded_at", "served_card_json"),
    "users": ("id", "access_level"),
    "futures_markets": ("id",),
}


def test_every_column_the_exporter_reads_exists_in_the_models() -> None:
    """The four-layer audit went stale against the schema (#12516); this export may not."""
    from app.models.models import Base

    combined = (
        bx.psql_program(AS_OF, bx.DEFAULT_EXCLUDED_ACCESS_LEVELS)
        + "\n"
        + bx.card_freeze_psql_program(AS_OF, bx.DEFAULT_EXCLUDED_ACCESS_LEVELS)
    )
    for table, columns in EXPORT_READS.items():
        assert table in Base.metadata.tables and f" {table} " in combined
        for column in columns:
            assert column in Base.metadata.tables[table].c, f"{table}.{column}"
            assert column in combined, f"{table}.{column}"
    for key in ("card_a_id", "card_b_id", "verdict", "is_check", "user_id"):
        assert f"served_card_json->>'{key}'" in combined
