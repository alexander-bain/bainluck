"""#16311 Phase 2: read-only behavioral export and the E1 ablation, on synthetic data only."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.research_loop import behavioral_ablation as ba  # noqa: E402
from tools.research_loop import behavioral_export as bx  # noqa: E402
from tools.research_loop import single_engine as engine  # noqa: E402
from tools.research_loop.schema import init_warehouse  # noqa: E402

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


def _export(cards=None, discover=None, edges=None) -> bx.BehavioralExport:
    return bx.BehavioralExport(
        as_of="2026-01-15 00:00:00+00",
        excluded_access_levels=bx.DEFAULT_EXCLUDED_ACCESS_LEVELS,
        cards=cards or {},
        discover=discover or {},
        arena_edges=edges or [],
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
    assert dropped == {"sealed_card_markets": 1, "sealed_discover_markets": 1, "sealed_arena_duels": 100}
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
    text = json.dumps(report)
    assert "atom-" not in text and "key-" not in text and "10000" not in text


# ---------------------------------------------------------------------------
# Exporter
# ---------------------------------------------------------------------------


def test_read_only_program_shape() -> None:
    program = bx.psql_program(AS_OF, bx.DEFAULT_EXCLUDED_ACCESS_LEVELS)
    lines = program.strip().splitlines()
    assert lines[1] == "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;"
    assert lines[-1] == "ROLLBACK;"
    assert program.count("\\copy (") == 3
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|ALTER|DROP|CREATE|GRANT)\b", program, re.I)
    for forbidden in ("email", "item_name", "session_id", "card_a_title", "note"):
        assert forbidden not in program
    assert "provenance" in program and "'2026-01-15 00:00:00+00'" in program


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


def test_export_round_trips_and_its_receipt_names_no_market() -> None:
    export = bx.fold_export(
        [{"card_id": "srv-5", "market_id": "4242", "card_up": "3", "card_down": "1"}],
        [{"market_id": "4243", "provenance": "user", "by_grader": "f", "impressions": "9",
          "detail_clicks": "0", "dismiss_readers": "0", "active_like_readers": "1"}],
        [{"card_a": "4242", "card_b": "4244", "verdict": "b_better", "is_check": "false",
          "expert": "f", "has_player": "t", "by_grader": "f", "a_is_market": "t",
          "b_is_market": "t", "n": "2"}],
        as_of=AS_OF,
    )
    assert bx.BehavioralExport.from_json(json.loads(json.dumps(export.to_json()))) == export
    receipt = json.dumps(bx.summarize(export))
    assert "4242" not in receipt and "4243" not in receipt and "4244" not in receipt
    assert bx.summarize(export)["arena_duels"] == 2
    with pytest.raises(ValueError):
        bx.BehavioralExport.from_json({**export.to_json(), "schema": "other"})


EXPORT_READS = {
    "guess_card_ratings": ("day_pt", "card_id", "card_up", "card_down", *(f"down_{r}" for r in bx.DOWN_REASONS)),
    "guess_card_user_ratings": ("user_id", "day_pt", "card_id", "target", "vote", "reason"),
    "guess_rodeo_cards": ("id", "market_id"),
    "discover_interactions": ("id", "user_id", "item_type", "item_id", "action", "created_at", "provenance"),
    "ranking_grades": ("surface", "expert", "graded_at", "served_card_json"),
    "users": ("id", "access_level"),
    "futures_markets": ("id",),
}


def test_every_column_the_exporter_reads_exists_in_the_models() -> None:
    """The four-layer audit went stale against the schema (#12516); this export may not."""
    from app.models.models import Base

    program = bx.psql_program(AS_OF, bx.DEFAULT_EXCLUDED_ACCESS_LEVELS)
    for table, columns in EXPORT_READS.items():
        assert table in Base.metadata.tables and f" {table} " in program
        for column in columns:
            assert column in Base.metadata.tables[table].c, f"{table}.{column}"
            assert column in program, f"{table}.{column}"
    for key in ("card_a_id", "card_b_id", "verdict", "is_check", "user_id"):
        assert f"served_card_json->>'{key}'" in program
