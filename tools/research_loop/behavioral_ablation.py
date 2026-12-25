"""Offline grouped-CV ablation: E1 alone vs E1 plus bounded behavioral taste (#16311).

The control arm is the development E1 ranker exactly as the research harness
fits it: the same grouped folds (``eval_harness._partition``), the same
pairwise filtering and the same blinded held-out items. The treatment arm takes
the control arm's held-out scores and applies
:func:`app.utils.behavioral_taste_signals.rank_taste_adjustment` multiplicatively
(``utility * (1 + delta)``, the module's documented use). Nothing is fitted on
behavioral data, so a fold's labels can never reach its own adjustment.

Guards:
- Sealed development records are refused by the partition, and every piece of
  behavioral evidence that touches a sealed market (card thumbs, Discover
  counts, Arena duels on either side) is dropped *before* aggregation, so a
  sealed duel cannot move a development market's Bradley-Terry score.
- Markets join by database market id only (``market_atoms.market_id``).
- Great stays distinct from Keep: Great@20 counts Great only, the AUC is
  Great vs Keep, and Dull@20 is reported separately.
- Below the coverage floor the report says UNDERPOWERED and withholds every
  delta. A verdict needs the exact discordant-slot test at ``alpha``.

This is retrospective offline evidence only. It writes no database row and
changes no live ranking.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
for _p in (str(_REPO_ROOT), str(_BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.utils.behavioral_taste_signals import (  # noqa: E402
    DEFAULT_MAX_RANK_DELTA,
    ArenaDuelEdge,
    BehavioralTasteProfile,
    DiscoverInteractionCounts,
    GameCardRatingCounts,
    aggregate_arena_duel_counts,
    build_behavioral_taste_profile,
    rank_taste_adjustment,
)
from tools.research_loop import eval_harness as ev  # noqa: E402
from tools.research_loop.behavioral_export import (  # noqa: E402
    BehavioralExport,
    has_qualifying_card_freeze,
)
from tools.research_loop.single_engine import (  # noqa: E402
    BaseRanker,
    E1_SingleStack,
    MarketItem,
    PairwisePair,
    ScoreOutput,
    load_training_dataset,
)

REPORT_SCHEMA = "behavioral_ablation_v1"
CONTROL = "E1_SingleStack"
TREATMENT = "E1_SingleStack+behavioral"


@dataclass(frozen=True)
class AblationConfig:
    k: int = 20
    max_delta: float = DEFAULT_MAX_RANK_DELTA
    min_covered_items: int = 50
    min_covered_great: int = 10
    alpha: float = 0.05


# ---------------------------------------------------------------------------
# Behavioral profiles
# ---------------------------------------------------------------------------


def build_profiles(
    export: BehavioralExport,
    *,
    sealed_market_ids: set[str],
) -> tuple[dict[str, BehavioralTasteProfile], dict[str, int]]:
    """Fold the export into one profile per market id, sealed evidence removed first."""
    sealed = {str(m) for m in sealed_market_ids}
    dropped = {
        "sealed_card_markets": 0,
        "sealed_discover_markets": 0,
        "sealed_arena_duels": 0,
        "unfrozen_card_markets": 0,
    }

    cards: dict[str, GameCardRatingCounts] = {}
    if not has_qualifying_card_freeze(export.as_of, export.cards_status, export.cards_frozen_at):
        dropped["unfrozen_card_markets"] = len(export.cards)
    else:
        for market, c in export.cards.items():
            if market in sealed:
                dropped["sealed_card_markets"] += 1
                continue
            cards[market] = GameCardRatingCounts(
                up=c["up"],
                down=c["down"],
                unknown_subject=c["unknown_subject"],
                too_hard=c["too_hard"],
                too_obvious=c["too_obvious"],
                confusing=c["confusing"],
                not_interesting=c["not_interesting"],
            )

    discover: dict[str, DiscoverInteractionCounts] = {}
    for market, d in export.discover.items():
        if market in sealed:
            dropped["sealed_discover_markets"] += 1
            continue
        discover[market] = DiscoverInteractionCounts(
            likes=d["active_like_readers"],
            pins=0,
            dismisses=d["dismiss_readers"],
            detail_clicks=d["detail_clicks"],
            impressions=d["impressions"],
        )

    edges = []
    for e in export.arena_edges:
        if e["item_a"] in sealed or e["item_b"] in sealed:
            dropped["sealed_arena_duels"] += int(e["weight"])
            continue
        edges.append(
            ArenaDuelEdge(
                item_a=e["item_a"], item_b=e["item_b"], outcome=e["outcome"], weight=e["weight"]
            )
        )
    arena = aggregate_arena_duel_counts(edges)

    profiles = {
        market: build_behavioral_taste_profile(
            market,
            source_kind="market",
            card_ratings=cards.get(market),
            discover=discover.get(market),
            arena=arena.get(market),
        )
        for market in sorted(set(cards) | set(discover) | set(arena))
    }
    return profiles, dropped


def sealed_market_ids(conn: sqlite3.Connection) -> set[str]:
    """Market ids of sealed records, read for exclusion only (no grade is read)."""
    ids = {
        str(r[0])
        for r in conn.execute(
            "SELECT DISTINCT market_id FROM market_atoms "
            "WHERE is_sealed_eval = 1 AND market_id IS NOT NULL"
        )
    }
    for (raw,) in conn.execute(
        "SELECT market_ids_json FROM unified_judgments "
        "WHERE is_sealed_eval = 1 AND market_ids_json IS NOT NULL"
    ):
        try:
            values = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(values, list):
            ids.update(str(v) for v in values if v is not None)
    return ids


def market_ids_by_atom(conn: sqlite3.Connection) -> dict[str, str]:
    return {
        str(atom): str(market)
        for atom, market in conn.execute(
            "SELECT atom_id, market_id FROM market_atoms WHERE market_id IS NOT NULL"
        )
    }


# ---------------------------------------------------------------------------
# Ablation
# ---------------------------------------------------------------------------


def _adjust(
    scores: Sequence[ScoreOutput],
    items: Sequence[MarketItem],
    market_by_atom: Mapping[str, str],
    profiles: Mapping[str, BehavioralTasteProfile],
    max_delta: float,
) -> list[ScoreOutput]:
    out = []
    for it, sc in zip(items, scores, strict=True):
        profile = profiles.get(market_by_atom.get(it.atom_id, ""))
        delta = rank_taste_adjustment(profile, max_delta) if profile else 0.0
        out.append(replace(sc, utility_score=sc.utility_score * (1.0 + delta), model_id=TREATMENT))
    return out


def _covered(
    it: MarketItem,
    market_by_atom: Mapping[str, str],
    profiles: Mapping[str, BehavioralTasteProfile],
) -> bool:
    profile = profiles.get(market_by_atom.get(it.atom_id, ""))
    return bool(profile and profile.n_eff > 0)


def _top_keys(scores: Sequence[ScoreOutput], k: int) -> list[str]:
    return [sc.item_key for sc in ev._raw_top(scores, k)]


def run_ablation(
    items: Sequence[MarketItem],
    pairs: Sequence[PairwisePair],
    *,
    market_by_atom: Mapping[str, str],
    profiles: Mapping[str, BehavioralTasteProfile],
    base_factory: Callable[[], BaseRanker] = E1_SingleStack,
    config: AblationConfig = AblationConfig(),
) -> dict[str, Any]:
    ev._check_items(items)
    folds, fold_meta, membership = ev._partition(items, pairs)
    n_folds = fold_meta["n_folds"]
    great_keys = {it.effective_key() for it in items if it.canonical_grade == "great"}

    covered = [it for it in items if _covered(it, market_by_atom, profiles)]
    coverage = {
        "n_items": len(items),
        "n_great": len(great_keys),
        "n_keep": sum(it.canonical_grade == "keep" for it in items),
        "n_dull": sum(it.canonical_grade == "dull" for it in items),
        "covered_items": len(covered),
        "covered_great": sum(it.canonical_grade == "great" for it in covered),
        "covered_keep": sum(it.canonical_grade == "keep" for it in covered),
        "covered_dull": sum(it.canonical_grade == "dull" for it in covered),
        "unmapped_items": sum(it.atom_id not in market_by_atom for it in items),
    }
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "evidence": "retrospective_development_cv",
        "live_ranking_change": "none",
        "arms": [CONTROL, TREATMENT],
        "max_delta": config.max_delta,
        "k": config.k,
        "folds": fold_meta,
        "coverage": coverage,
        "status": "UNDERPOWERED",
        "verdict": None,
        "comparison": None,
    }
    if (
        n_folds < 2
        or coverage["covered_items"] < config.min_covered_items
        or coverage["covered_great"] < config.min_covered_great
    ):
        report["reason"] = (
            f"needs >= {config.min_covered_items} graded items and "
            f">= {config.min_covered_great} Greats with behavioral evidence"
        )
        return report

    per_fold = []
    control_top: list[str] = []
    treatment_top: list[str] = []
    for f in range(n_folds):
        train = [it for it, fold in zip(items, folds) if fold != f]
        held = [it for it, fold in zip(items, folds) if fold == f]
        train_pairs = ev._filter_non_leaking_pairs(pairs, held, membership=membership)
        model = base_factory()
        model.fit(train, train_pairs)
        control = model.predict([ev._blind_item(it) for it in held])
        treatment = _adjust(control, held, market_by_atom, profiles, config.max_delta)
        cm = ev._compute_slice_metrics(held, control, k=config.k)
        tm = ev._compute_slice_metrics(held, treatment, k=config.k)
        moved = sum(
            a.item_key != b.item_key
            for a, b in zip(ev._raw_top(control, config.k), ev._raw_top(treatment, config.k))
        )
        included_in_top_k = (
            cm.get("slots_at_20") == config.k
            and tm.get("slots_at_20") == config.k
            and cm.get("great_at_20") is not None
            and tm.get("great_at_20") is not None
            and cm.get("dull_at_20") is not None
            and tm.get("dull_at_20") is not None
        )
        row = {
            "fold": f,
            "n": len(held),
            "top_slots_reordered": moved,
            "included_in_top_k": included_in_top_k,
        }
        for key in ("great_at_20", "dull_at_20", "roc_auc_great_vs_keep"):
            row[f"control_{key}"] = cm.get(key)
            row[f"treatment_{key}"] = tm.get(key)
        per_fold.append(row)
        if included_in_top_k:
            control_top += _top_keys(control, config.k)
            treatment_top += _top_keys(treatment, config.k)

    eligible_top_k_folds = [r for r in per_fold if r["included_in_top_k"]]

    def pooled(arm: str, key: str) -> int | None:
        if not eligible_top_k_folds:
            return None
        values = [r[f"{arm}_{key}"] for r in eligible_top_k_folds]
        return None if any(v is None for v in values) else int(sum(values))

    def wtl(key: str, higher_is_better: bool = True) -> dict[str, int]:
        out = {"win": 0, "tie": 0, "loss": 0, "undefined": 0}
        for r in per_fold:
            c, t = r[f"control_{key}"], r[f"treatment_{key}"]
            if c is None or t is None:
                out["undefined"] += 1
            elif math.isclose(c, t, abs_tol=1e-12):
                out["tie"] += 1
            elif (t > c) == higher_is_better:
                out["win"] += 1
            else:
                out["loss"] += 1
        return out

    aucs = [
        r["treatment_roc_auc_great_vs_keep"] - r["control_roc_auc_great_vs_keep"]
        for r in per_fold
        if r["control_roc_auc_great_vs_keep"] is not None
        and r["treatment_roc_auc_great_vs_keep"] is not None
    ]
    exact = (
        ev.exact_discordant_permutation_test(set(treatment_top), set(control_top), great_keys)
        if eligible_top_k_folds and treatment_top
        else None
    )
    great_c, great_t = pooled("control", "great_at_20"), pooled("treatment", "great_at_20")
    dull_c, dull_t = pooled("control", "dull_at_20"), pooled("treatment", "dull_at_20")
    comparison = {
        "eligible_top_k_folds": len(eligible_top_k_folds),
        "eligible_top_k_slots": len(eligible_top_k_folds) * config.k,
        "pooled_control_great_at_20": great_c,
        "pooled_treatment_great_at_20": great_t,
        "delta_great_at_20": None if great_c is None or great_t is None else great_t - great_c,
        "pooled_control_dull_at_20": dull_c,
        "pooled_treatment_dull_at_20": dull_t,
        "delta_dull_at_20": None if dull_c is None or dull_t is None else dull_t - dull_c,
        "mean_delta_roc_auc_great_vs_keep": sum(aucs) / len(aucs) if aucs else None,
        "fold_wtl_great_at_20": wtl("great_at_20"),
        "fold_wtl_dull_at_20": wtl("dull_at_20", higher_is_better=False),
        "fold_wtl_auc_great_vs_keep": wtl("roc_auc_great_vs_keep"),
        "exact_discordant_test": exact,
    }
    report["per_fold"] = per_fold
    report["comparison"] = comparison
    report["status"] = "MEASURED"
    if exact is None or not eligible_top_k_folds:
        report["verdict"] = "no_full_top_k_folds"
    elif exact["p_value_one_sided"] < config.alpha:
        # More Greats bought with more Dulls is a tradeoff, never a win;
        # missing Dull change withholds the win as well.
        if comparison["delta_dull_at_20"] is None:
            report["verdict"] = "dull_change_unavailable"
        elif comparison["delta_dull_at_20"] <= 0:
            report["verdict"] = "behavioral_beats_e1_offline"
        else:
            report["verdict"] = "mixed_more_great_and_more_dull_offline"
    elif exact["p_value_lower_tail"] < config.alpha:
        report["verdict"] = "behavioral_worse_than_e1_offline"
    else:
        report["verdict"] = "no_detectable_difference"
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def run_from_warehouse(
    warehouse: Path,
    export: BehavioralExport,
    *,
    config: AblationConfig = AblationConfig(),
    grader_id: str | None = None,
    base_factory: Callable[[], BaseRanker] = E1_SingleStack,
) -> dict[str, Any]:
    conn = ev._open_warehouse(warehouse, include_sealed=False, save_to_db=False)
    try:
        ds = load_training_dataset(conn, include_sealed=False, grader_id=grader_id)
        items, pairs = ds["items"], ds["pairs"]
        sealed = sealed_market_ids(conn)
        by_atom = market_ids_by_atom(conn)
        if items or pairs:
            items, pairs, _, _ = ev._prepare_features(conn, list(items), list(pairs))
    finally:
        conn.rollback()
        conn.close()
    profiles, dropped = build_profiles(export, sealed_market_ids=sealed)
    report = run_ablation(
        items,
        pairs,
        market_by_atom=by_atom,
        profiles=profiles,
        base_factory=base_factory,
        config=config,
    )
    cards_eligible = has_qualifying_card_freeze(
        export.as_of, export.cards_status, export.cards_frozen_at
    )
    report["export_as_of"] = export.as_of
    report["export_cards_status"] = "frozen_snapshot" if cards_eligible else "withheld_unfrozen"
    report["export_cards_frozen_at"] = export.cards_frozen_at if cards_eligible else None
    report["excluded_access_levels"] = list(export.excluded_access_levels)
    report["export_exclusions"] = export.exclusions
    report["sealed_evidence_dropped"] = dropped
    report["profiles"] = len(profiles)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--warehouse", type=Path, required=True)
    parser.add_argument("--export", type=Path, required=True,
                        help="private JSON written by behavioral_export")
    parser.add_argument("--out", type=Path, help="write the aggregate report here (never overwritten)")
    parser.add_argument("--grader-id")
    parser.add_argument("--max-delta", type=float, default=DEFAULT_MAX_RANK_DELTA)
    args = parser.parse_args(argv)
    export = BehavioralExport.from_json(json.loads(args.export.read_text(encoding="utf-8")))
    report = run_from_warehouse(
        args.warehouse,
        export,
        config=AblationConfig(max_delta=args.max_delta),
        grader_id=args.grader_id,
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        with args.out.open("x", encoding="utf-8") as handle:
            handle.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
