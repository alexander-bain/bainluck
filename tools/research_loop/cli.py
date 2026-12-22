"""One-command CLI for the Bain Luck Discovery & Combination Research Loop.

Usage (from repo root, with Python 3.12):
    PYTHONDONTWRITEBYTECODE=1 python3.12 -B -m tools.research_loop.cli run-all \\
        --catalog /path/to/dec19_catalog.sqlite \\
        --out-dir /path/to/private-output-dir
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure repo root and backend/ are importable when invoked as script or module.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
for _p in (str(_REPO_ROOT), str(_BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools.research_loop.atomize import atomize_catalog
from tools.research_loop.combo_engine import (
    audit_historical_combos_redundancy,
    generate_and_rank_combinations,
)
from tools.research_loop.eval_harness import (
    run_characterized_pool_cv_benchmark,
    run_losco_89_great_benchmark,
    run_single_cv_benchmark,
)
from tools.research_loop.frame_extractor import populate_atom_semantics
from tools.research_loop.reconcile import (
    load_cached_gemini_traits,
    reconcile_all_grades,
)
from tools.research_loop.schema import init_warehouse
from tools.research_loop.single_engine import (
    B0_Random,
    B1_Discover_Incumbent,
    B2_FunRank_Hashed,
    E1_SingleStack,
    fetch_catalog_atoms,
    load_training_dataset,
    populate_discover_rank_pcts,
)
from tools.research_loop.stage_batches import stage_batches_1_and_2


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _print_step(title: str, t0: float, payload: dict[str, Any] | None = None) -> None:
    dt = time.perf_counter() - t0
    print(f"[{dt:6.2f}s] {title}", flush=True)
    if payload is not None:
        print(json.dumps(payload, indent=2, default=str)[:2000], flush=True)


def run_all(
    catalog_db: Path,
    out_dir: Path,
    *,
    as_of_iso: str = "2026-12-19T23:22:55+00:00",
    max_haystack: int = 20000,
    max_combo_candidates: int = 2500,
    top_k_combos: int = 120,
    skip_stage: bool = False,
) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    if out_dir.is_relative_to(_REPO_ROOT.resolve()):
        raise ValueError(
            f"out_dir ({out_dir}) must stay strictly outside the git repo ({_REPO_ROOT})"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    warehouse_db = out_dir / "research_warehouse.sqlite"
    if warehouse_db.exists():
        warehouse_db.unlink()
    for suf in ("-wal", "-shm"):
        side = Path(str(warehouse_db) + suf)
        if side.exists():
            side.unlink()

    summary: dict[str, Any] = {
        "started_at": _now_iso(),
        "catalog_db": str(catalog_db),
        "warehouse_db": str(warehouse_db),
        "as_of_iso": as_of_iso,
    }

    # 1. Load cached continuous gemini-decision-2 traits
    t0 = time.perf_counter()
    cached_traits = load_cached_gemini_traits()
    _print_step("Loaded cached Gemini Decision 2 traits", t0, {"trait_keys": len(cached_traits)})

    # 2. Atomize full catalog (51,589 markets -> permissive valid atoms + alias-aware clusters)
    t0 = time.perf_counter()
    atom_summary = atomize_catalog(
        catalog_db,
        warehouse_db,
        as_of_iso=as_of_iso,
        gemini_traits_by_title=cached_traits,
    )
    summary["atomize"] = atom_summary
    _print_step("Atomized catalog", t0, atom_summary)

    # 3. Reconcile all local human judgments (inheriting market_atoms cluster IDs)
    t0 = time.perf_counter()
    recon_summary = reconcile_all_grades(warehouse_db, catalog_db)
    summary["reconcile"] = recon_summary
    _print_step("Reconciled judgments", t0, recon_summary)

    # 4. Populate structured semantic frames (preserves cached Gemini traits + LLM rows)
    t0 = time.perf_counter()
    frame_summary = populate_atom_semantics(warehouse_db, overwrite_deterministic_only=True)
    summary["frames"] = frame_summary
    _print_step("Extracted AtomFrame semantics", t0, frame_summary)

    # 5. 5-Fold story_cluster_id Cross-Validation Benchmark (singles, leak-free uniform features)
    t0 = time.perf_counter()
    cv_report = run_single_cv_benchmark(warehouse_db, include_sealed=False, save_to_db=True)
    summary["single_cv"] = cv_report
    _print_step("Completed 5-Fold Cluster-CV benchmark", t0, cv_report.get("models"))

    # 5b. Unconfounded Within-Characterized-Pool CV (measures true Gemini Decision 2 trait lift)
    t0 = time.perf_counter()
    pool_cv_report = run_characterized_pool_cv_benchmark(
        warehouse_db, include_sealed=False, save_to_db=True
    )
    summary["characterized_pool_cv"] = pool_cv_report
    _print_step(
        "Completed Within-Characterized-Pool CV benchmark",
        t0,
        pool_cv_report.get("comparisons"),
    )

    # 6. LOSCO 89-Great Needle-in-a-Haystack Catalog Retrieval Benchmark
    t0 = time.perf_counter()
    losco_report = run_losco_89_great_benchmark(
        warehouse_db, max_haystack=max_haystack, save_to_db=True
    )
    summary["losco"] = losco_report
    _print_step("Completed LOSCO Needle-in-a-Haystack benchmark", t0, losco_report.get("models"))

    # 7. Fit production-candidate models on ALL non-sealed training data & score catalog
    t0 = time.perf_counter()
    conn = init_warehouse(warehouse_db)
    try:
        dataset = load_training_dataset(conn, include_sealed=False)
        train_items = dataset["items"]
        pairwise_pairs = dataset["pairs"]
        catalog_items = fetch_catalog_atoms(
            conn, book_valid_only=True, taste_valid_only=True, include_sealed=False
        )
        # Also exclude field_outcome_leg from standalone singles ranking (used for combos!)
        standalone_items = [
            it for it in catalog_items if it.atom_kind in ("binary_market", "field_market")
        ]
        populate_discover_rank_pcts(standalone_items)
        print(
            f"  Training on {len(train_items)} founder records + {len(pairwise_pairs)} pairwise prefs; "
            f"scoring {len(standalone_items)} valid standalone atoms...",
            flush=True,
        )
        models = {
            "B0_Random": B0_Random(),
            "B1_Discover_Incumbent": B1_Discover_Incumbent(),
            "B2_FunRank_Hashed": B2_FunRank_Hashed(),
            "E1_SingleStack": E1_SingleStack(mode="two_head_bt", use_cached_traits=False),
        }
        single_rankings: dict[str, list[dict[str, Any]]] = {}
        e1_score_map: dict[str, float] = {}
        for mname, model in models.items():
            model.fit(train_items, pairwise_pairs)
            preds = model.predict(standalone_items)
            # Attach metadata needed by stage_batches & preview
            by_id = {it.atom_id: it for it in standalone_items}
            rows = []
            for pred in preds:
                it = by_id[pred.atom_id]
                rows.append(
                    {
                        "atom_id": pred.atom_id,
                        "market_id": None,
                        "source": it.source,
                        "external_id": it.external_id,
                        "atom_kind": it.atom_kind,
                        "title": it.raw_title,
                        "canonical_proposition": it.canonical_proposition,
                        "category": it.category or it.llm_sport_category or "",
                        "llm_sport_category": it.llm_sport_category or "",
                        "macro_domain": it.macro_domain or "",
                        "p_market": it.p_market,
                        "volume_24h": it.volume_24h,
                        "old_1450_eligible": it.old_1450_eligible,
                        "discover_incumbent_score": it.discover_incumbent_score,
                        "discover_rank": it.discover_rank,
                        "story_cluster_id": it.story_cluster_id,
                        "entailment_group_id": it.entailment_group_id,
                        "alias_subject_id": it.alias_subject_id,
                        "primary_entity": it.primary_entity,
                        "p_playable": pred.p_playable,
                        "p_great_given_playable": pred.p_great_given_playable,
                        "p_great": pred.p_great,
                        "utility_score": pred.utility_score,
                        "blind_spot_score": pred.blind_spot_score,
                        "predicted_grade": pred.predicted_grade,
                        "rank": 0,
                    }
                )
            rows.sort(key=lambda r: (-r["utility_score"], r["atom_id"]))
            for idx, r in enumerate(rows, 1):
                r["rank"] = idx
            single_rankings[mname] = rows
            if mname == "E1_SingleStack":
                e1_score_map = {r["atom_id"]: float(r["utility_score"]) for r in rows}

        # 8. Combination Engine (Stage 0 Anti-Redundancy + G1..G5)
        t_combo = time.perf_counter()
        combos = generate_and_rank_combinations(
            warehouse_db,
            max_candidates=max_combo_candidates,
            top_k=top_k_combos,
            single_scores=e1_score_map,
        )
        gen_counts: dict[str, int] = {}
        for c in combos:
            gen_counts[c.generator] = gen_counts.get(c.generator, 0) + 1
        summary["combos"] = {
            "total_ranked": len(combos),
            "by_generator": dict(sorted(gen_counts.items())),
            "ordinary_ingredient_count": sum(c.ordinary_ingredients for c in combos),
        }
        _print_step("Generated & ranked combinations (G1-G5)", t_combo, summary["combos"])

        # 9. Audit historical pairwise/bundle records for redundancy veto stats
        hist_pairs = conn.execute(
            """
            SELECT judgment_uid, atom_ids_json, right_atom_ids_json, shown_text_json, canonical_grade
            FROM unified_judgments
            WHERE judgment_type IN ('pairwise_pref', 'group_vs_single')
              AND is_repeat_swap = 0
            """
        ).fetchall()
        combo_audit_rows = []
        for r in hist_pairs:
            left_ids = json.loads(r["atom_ids_json"] or "[]")
            right_ids = json.loads(r["right_atom_ids_json"] or "[]")
            ids = list(dict.fromkeys(left_ids + right_ids))
            if len(ids) >= 2:
                combo_audit_rows.append(
                    {"id": r["judgment_uid"], "atom_ids": ids, "grade": r["canonical_grade"]}
                )
        redundancy_audit = audit_historical_combos_redundancy(conn, combo_audit_rows)
        summary["historical_redundancy_audit"] = redundancy_audit
        _print_step("Historical pair redundancy audit", t_combo, redundancy_audit)
    finally:
        conn.close()

    # 10. Stage Batch 1 (50 Singles) and Batch 2 (50 Combinations v2)
    if not skip_stage:
        t_st = time.perf_counter()
        stage_summary = stage_batches_1_and_2(
            warehouse_db,
            out_dir,
            single_rankings=single_rankings,
            combo_candidates=combos,
        )
        summary["staged_batches"] = stage_summary
        _print_step("Staged Batch 1 & Batch 2 prospective decks", t_st, stage_summary)

    # Save full run summary JSON (strictly outside git repo)
    summary["finished_at"] = _now_iso()
    summary_path = out_dir / "run_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"\nDONE. Full summary written to {summary_path}", flush=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run-all", help="Execute full offline discovery + combo pipeline")
    p_run.add_argument("--catalog", type=Path, required=True)
    p_run.add_argument("--out-dir", type=Path, required=True)
    p_run.add_argument("--as-of", default="2026-12-19T23:22:55+00:00")
    p_run.add_argument("--max-haystack", type=int, default=20000)
    p_run.add_argument("--max-combo-candidates", type=int, default=2500)
    p_run.add_argument("--top-k-combos", type=int, default=120)
    p_run.add_argument("--skip-stage", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "run-all":
        run_all(
            args.catalog,
            args.out_dir,
            as_of_iso=args.as_of,
            max_haystack=args.max_haystack,
            max_combo_candidates=args.max_combo_candidates,
            top_k_combos=args.top_k_combos,
            skip_stage=args.skip_stage,
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
