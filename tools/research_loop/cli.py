"""Resumable research stages. Only explicitly paid commands can call Gemini.

Run from the repository root with python -m tools.research_loop.cli COMMAND --out-dir DIR.
Use prepare once per immutable snapshot. Keep DIR, source config, plans and grades
outside git. Inspect status at any time. Reuse --run-id across provider retries.
Offline benchmarks and actual prospective evaluations have separate entry points
under evaluate. A proposal does not authorize an assignment.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

# Ensure repo root and backend/ are importable when invoked as script or module.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
for _p in (str(_REPO_ROOT), str(_BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools.research_loop.atomize import atomize_catalog
from tools.research_loop.checkpoints import (
    StageError,
    benchmark_signature,
    outside_git,
    receipt,
    stage,
    status,
    writer,
)
from tools.research_loop.reconcile import (
    _default_sources_config,
    load_cached_gemini_traits,
    reconcile_all_grades,
)
from tools.research_loop.schema import sha256_file, sha256_json

_AS_OF = "2026-12-19T23:22:55+00:00"
_BENCHMARKS = ("single_cv", "characterized_pool_cv", "losco")


def _private_file(file: Path) -> Path:
    path = outside_git(file)
    if not path.is_file():
        raise StageError("Missing private input file")
    return path


def _grader(file: Path | None) -> str | None:
    if file is None:
        return None
    text = _private_file(file).read_text(encoding="utf-8").strip()
    if not text or len(text.splitlines()) != 1:
        raise StageError("Supply exactly one grader in the private grader file")
    return text


def _sources(file: Path) -> dict[str, Path]:
    """Resolve only explicitly supplied source files."""
    file = _private_file(file)
    supplied = json.loads(file.read_text(encoding="utf-8"))
    keys = _default_sources_config().keys()
    if not isinstance(supplied, dict) or not supplied or supplied.keys() - keys:
        raise StageError(
            "Expected an explicit map of known historical source names to paths"
        )
    result = {}
    for key in supplied:
        source = outside_git(file.parent / supplied[key])
        directory = key in (
            "arena_dir",
            "practice_852_dir",
            "exceptional_dir",
            "exports_1213_catalog",
        )
        if not (source.is_dir() if directory else source.is_file()):
            raise StageError(
                "A configured historical input is absent or of the wrong type"
            )
        result[key] = source
    return result


def prepare(
    catalog: Path,
    out_dir: Path,
    *,
    as_of_iso: str = _AS_OF,
    sources: Path | None = None,
    prior_warehouse: Path | None = None,
    grader_id: str | None = None,
) -> dict:
    catalog = _private_file(catalog)
    cfg = _sources(sources) if sources else None
    if prior_warehouse is not None:
        prior_warehouse = _private_file(prior_warehouse)
    digest = sha256_file(catalog)
    with writer(out_dir, create=True) as (db, conn):
        snapshots = conn.execute(
            "SELECT source_db_sha256, exported_at FROM catalog_snapshots"
        ).fetchall()
        atoms = conn.execute("SELECT count(*) FROM market_atoms").fetchone()[0]
        if snapshots or atoms:
            if (
                len(snapshots) != 1
                or tuple(snapshots[0]) != (digest, as_of_iso)
                or not atoms
            ):
                raise StageError(
                    "Snapshot mismatch or incomplete warehouse. Preserve this directory"
                )
            if prior_warehouse:
                prior = conn.execute(
                    "SELECT value_json FROM run_metadata WHERE key='prior_snapshot_id'"
                ).fetchone()
                with closing(
                    sqlite3.connect(prior_warehouse.as_uri() + "?mode=ro", uri=True)
                ) as src:
                    ids = src.execute(
                        "SELECT snapshot_id FROM catalog_snapshots"
                    ).fetchall()
                if not prior or ids != [(json.loads(prior[0]),)]:
                    raise StageError("Existing snapshot has different ancestry")
            result = {"atomize": {"status": "existing", "total_atoms": atoms}}
        else:

            def build():
                traits = (
                    load_cached_gemini_traits(
                        exceptional_dir=cfg["exceptional_dir"],
                        catalog_db_path=catalog,
                    )
                    if cfg and "exceptional_dir" in cfg
                    else {}
                )
                report = atomize_catalog(
                    catalog,
                    db,
                    as_of_iso=as_of_iso,
                    gemini_traits_by_title=traits,
                    prior_warehouse=prior_warehouse,
                )
                if not report["total_atoms"] or report["source_db_sha256"] != digest:
                    raise StageError("Catalog is empty or changed during atomization")
                return report

            result = {"atomize": stage(conn, "atomize", build)}
        # Reconciliation appends idempotently. Existing prospective and paid
        # records stay intact when an additional historical export arrives.
        if cfg:

            def reconcile():
                report = reconcile_all_grades(
                    db, catalog, sources_config=cfg, founder_id=grader_id
                )
                if (
                    not report.get("sources_loaded", {}).get("taste_arena_duel")
                    and not conn.execute(
                        "SELECT 1 FROM unified_judgments LIMIT 1"
                    ).fetchone()
                ):
                    return {"status": "pending_grades"}
                return report

            result["reconcile"] = stage(conn, "reconcile", reconcile)
        else:
            exists = conn.execute("SELECT 1 FROM unified_judgments LIMIT 1").fetchone()
            result["reconcile"] = {"status": "existing" if exists else "pending_grades"}
        return result


def _provider(args: argparse.Namespace) -> dict:
    if not args.paid or not args.run_id or not args.run_id.strip():
        raise StageError("Provider stages require --paid and a stable --run-id")
    from tools.research_loop.gemini_adapter import GeminiAdapter, SpendLedger
    from tools.research_loop.semantics import extract_semantics, semantic_status

    with writer(args.out_dir) as (db, conn):
        if conn.execute(
            "SELECT 1 FROM run_metadata WHERE key='prior_snapshot_id'"
        ).fetchone():
            raise StageError(
                "Child inventories are offline only until a shared spend ledger is available"
            )
        verify = args.cmd == "verify-combos"
        size = args.development_panel
        panel = f"panel-{size}"
        ledger_key = sha256_json(["panel-run", args.run_id])
        if size:
            if (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='tier1_panel' AND type='table'"
                ).fetchone()
                and conn.execute(
                    "SELECT 1 FROM tier1_panel WHERE size<>? LIMIT 1", (size,)
                ).fetchone()
            ):
                raise StageError("Resume the existing development panel size")
            checkpoint = receipt(conn, panel)
            if checkpoint and checkpoint.get("input") != ledger_key:
                raise StageError("Resume the panel with its original --run-id")
            if verify and checkpoint.get("state") != "complete":
                raise StageError(
                    "Complete development panel extraction before verification"
                )
        elif verify and semantic_status(conn)["status"] != "complete":
            raise StageError("Complete Tier 1 before verification")
        with closing(SpendLedger(conn, run_id=args.run_id)) as ledger:
            adapter = GeminiAdapter(ledger)
            if not verify and size:
                from tools.research_loop.semantics import extract_development_panel

                return stage(
                    conn,
                    panel,
                    lambda: asyncio.run(
                        extract_development_panel(
                            conn,
                            adapter,
                            size=size,
                            resume=args.resume,
                            batch_size=args.batch_size,
                            concurrency=args.concurrency,
                        )
                    ),
                    resume_key=ledger_key,
                )
            if verify:
                from tools.research_loop.combo_engine import semantic_shortlist
                from tools.research_loop.combo_verification import verify_combinations

                scope = (
                    {"limit": 100, "development_panel": size}
                    if size
                    else {"limit": 300}
                )
                if args.evidence is not None:
                    from .prospective import _read

                    scope["evidence"] = _read(_private_file(args.evidence))
                candidates = semantic_shortlist(db, **scope)
                if not candidates:
                    raise StageError("No Stage 0 candidates to verify")

                def verify_candidates():
                    counts = asyncio.run(
                        verify_combinations(
                            db,
                            candidates,
                            adapter=adapter,
                            resume=args.resume,
                            **scope,
                        )
                    )
                    return {
                        **counts,
                        "status": "partial" if counts.get("pending") else "complete",
                    }

                return stage(
                    conn, f"verify-{panel}" if size else args.cmd, verify_candidates
                )
            name = (
                "pilot"
                if args.pilot_only
                else ("embeddings" if args.embeddings_only else args.cmd)
            )
            return stage(
                conn,
                name,
                lambda: asyncio.run(
                    extract_semantics(
                        conn,
                        adapter,
                        pilot_only=args.pilot_only,
                        embeddings_only=args.embeddings_only,
                        resume=args.resume,
                        max_atoms=args.max_atoms,
                        concurrency=args.concurrency,
                        batch_size=args.batch_size,
                    )
                ),
            )


def _benchmarks(
    db: Path,
    conn: sqlite3.Connection,
    benchmark: str,
    max_haystack: int,
    resume: bool,
    grader_id: str | None,
) -> dict:
    from tools.research_loop.eval_harness import (
        run_characterized_pool_cv_benchmark,
        run_losco_89_great_benchmark,
        run_single_cv_benchmark,
    )
    from tools.research_loop.single_engine import load_training_dataset

    calls = {
        "single_cv": lambda: run_single_cv_benchmark(
            db, include_sealed=False, save_to_db=True, grader_id=grader_id
        ),
        "characterized_pool_cv": lambda: run_characterized_pool_cv_benchmark(
            db, include_sealed=False, save_to_db=True, grader_id=grader_id
        ),
        "losco": lambda: run_losco_89_great_benchmark(
            db, max_haystack=max_haystack, save_to_db=True, grader_id=grader_id
        ),
    }
    has_grades = bool(
        load_training_dataset(conn, include_sealed=False, grader_id=grader_id)["items"]
    )
    signature = benchmark_signature(conn) if has_grades else None
    reports = {}
    for name in _BENCHMARKS if benchmark == "all" else (benchmark,):

        def execute(name=name):
            if not has_grades:
                return {"status": "pending_grades"}
            result = calls[name]()
            if (
                name == "characterized_pool_cv"
                and result.get("status") == "insufficient_data"
            ):
                return {**result, "status": "pending_characterized_pool"}
            return result

        reports[name] = stage(
            conn,
            name,
            execute,
            resume=resume,
            resume_key=(
                sha256_json([signature, name, max_haystack, grader_id])
                if has_grades
                else None
            ),
        )
    return reports


def _rank(
    conn: sqlite3.Connection, grader_id: str | None, *, fixed_baseline: bool = False
) -> dict:
    from tools.research_loop.eval_harness import _prepare_features
    from tools.research_loop.single_engine import (
        B0_Random,
        B1_Discover_Incumbent,
        B2_FunRank_Hashed,
        E1_SingleStack,
        fetch_catalog_atoms,
        load_training_dataset,
        populate_discover_rank_pcts,
    )

    catalog = fetch_catalog_atoms(
        conn, book_valid_only=True, taste_valid_only=True, include_sealed=False
    )
    # Also exclude field_outcome_leg from standalone singles ranking (used for combos!)
    catalog_items = [
        it
        for it in catalog
        if not it.event_linked and it.atom_kind in ("binary_market", "field_market")
    ]
    populate_discover_rank_pcts(catalog_items)
    if not catalog_items:
        raise StageError("Missing standalone atoms")
    models = {
        "B0_Random": B0_Random(),
        "B1_Discover_Incumbent": B1_Discover_Incumbent(),
    }
    train_items, pairwise_pairs = [], []
    if not fixed_baseline:
        dataset = load_training_dataset(
            conn,
            include_sealed=False,
            grader_id=grader_id,
            include_completed_refit=grader_id is not None,
        )
        if not dataset["items"]:
            raise StageError("Missing development grades")
        train_items, pairwise_pairs, catalog_items, tier1 = _prepare_features(
            conn, dataset["items"], dataset["pairs"], catalog_items
        )
        models["B2_FunRank_Hashed"] = B2_FunRank_Hashed()
        models["E1_SingleStack"] = E1_SingleStack(
            mode="two_head_bt", use_cached_traits=False, use_tier1=tier1
        )
    single_rankings: dict[str, list[dict[str, Any]]] = {}
    for mname, model in models.items():
        model.fit(train_items, pairwise_pairs)
        if mname == "E1_SingleStack":
            from .competitive import check_features

            check_features(model.feature_names)
        preds = model.predict(catalog_items)
        # Attach metadata needed by stage_batches & preview
        by_id = {it.atom_id: it for it in catalog_items}
        rows = []
        for pred in preds:
            it = by_id[pred.atom_id]
            rows.append(
                {
                    "atom_id": pred.atom_id,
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
                    **(
                        {"b1_input_v1": B1_Discover_Incumbent.input_state(it)}
                        if mname == "B1_Discover_Incumbent" else {}
                    ),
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
    return single_rankings


def _fixed_baseline(db: Path, conn: sqlite3.Connection) -> dict:
    from tools.research_loop.stage_batches import stage_batches_1_and_2

    report = stage_batches_1_and_2(
        db,
        db.parent,
        single_rankings=_rank(conn, None, fixed_baseline=True),
        combo_candidates=[],
        fixed_baseline=True,
    )
    report["status"] = report["batch_1"]["status"]
    return report


def _propose(
    db: Path,
    conn: sqlite3.Connection,
    *,
    top_k_combos: int,
    max_combo_candidates: int,
    grader_id: str | None,
    fresh_evidence: dict | None = None,
) -> dict:
    """Keep verified controls together with their candidates. Never stage an offline guess."""
    from tools.research_loop.combo_engine import semantic_shortlist
    from tools.research_loop.combo_verification import verified_combinations
    from tools.research_loop.semantics import semantic_status
    from tools.research_loop.stage_batches import stage_batches_1_and_2

    verified = []
    if semantic_status(conn)["status"] == "complete":
        scope = {"evidence": fresh_evidence} if fresh_evidence is not None else {}
        verified = verified_combinations(db, semantic_shortlist(db, limit=300, **scope))
    controls = [c for c in verified if c.generator == "matched_random_control"]
    ranked = [c for c in verified if c.generator != "matched_random_control"]
    result = stage_batches_1_and_2(
        db,
        db.parent,
        single_rankings=_rank(conn, grader_id),
        grader_id=grader_id,
        combo_candidates=ranked[: min(max_combo_candidates, top_k_combos)],
        control_combo_candidates=controls,
        require_verified=True,
        fresh_evidence=fresh_evidence,
    )
    if any(
        result[name].get("count", 0) != 50 and result[name].get("status") != "evaluated"
        for name in ("batch_1", "batch_2")
    ):
        result["status"] = "partial_proposal"
    return result


def run_all(
    catalog_db: Path,
    out_dir: Path,
    *,
    as_of_iso: str = _AS_OF,
    max_haystack: int = 20000,
    max_combo_candidates: int = 2500,
    top_k_combos: int = 300,
    skip_stage: bool = False,
    sources: Path | None = None,
    prior_warehouse: Path | None = None,
    resume: bool = False,
    grader_id: str | None = None,
    fresh_evidence: dict | None = None,
) -> dict[str, Any]:
    """Offline-only convenience path. Provider operations are never implicit."""
    report = prepare(
        catalog_db,
        out_dir,
        as_of_iso=as_of_iso,
        sources=sources,
        prior_warehouse=prior_warehouse,
        grader_id=grader_id,
    )
    with writer(out_dir) as (db, conn):
        report.update(_benchmarks(db, conn, "all", max_haystack, resume, grader_id))
        if not skip_stage:
            if report["single_cv"].get("status") != "ok":
                report["staged_batches"] = {"status": "pending_benchmark"}
            elif fresh_evidence is None:
                report["staged_batches"] = {"status": "pending_selection_evidence"}
            else:
                from .competitive import selection_input

                selection_input(fresh_evidence)
                report["staged_batches"] = stage(
                    conn,
                    "propose-fresh",
                    lambda: _propose(
                        db,
                        conn,
                        max_combo_candidates=max_combo_candidates,
                        top_k_combos=top_k_combos,
                        grader_id=grader_id,
                        fresh_evidence=fresh_evidence,
                    ),
                )
    return report


def _positive(value: str) -> int:
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("Expected a positive count")
    return n


def _panel_size(value: str) -> int:
    n = int(value)
    if n % 2 or not 512 <= n <= 2048:
        raise argparse.ArgumentTypeError("Choose an even panel size from 512 to 2048")
    return n


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="cmd", required=True)

    def command(name, help):
        p = sub.add_parser(name, help=help, allow_abbrev=False)
        p.add_argument("--out-dir", type=Path, required=True)
        return p

    recovery = command(
        "resume-proposal", "Recover original proposal artifacts without reranking"
    )
    recovery.add_argument("--batch", type=int, choices=(1, 2), required=True)
    fresh = command(
        "propose-fresh", "Offline shared-inventory ranking trial with verified pairs"
    )
    fresh.add_argument("--evidence", type=Path, required=True)
    fresh.add_argument("--grader-file", type=Path, required=True)
    command("status", "Inspect coverage, ledger counts and stage receipts read-only")
    build = command(
        "prepare",
        "Initialize an immutable catalog and optionally ingest historical grades",
    )
    run = command(
        "run-all", "Prepare, benchmark and propose from existing verified data offline"
    )
    for p in (build, run):
        p.add_argument("--catalog", type=Path, required=True)
        p.add_argument("--as-of", default=_AS_OF)
        p.add_argument(
            "--prior-warehouse",
            type=Path,
            help="Inherit stable splits from the previous snapshot read-only",
        )
        p.add_argument(
            "--sources", type=Path, help="Explicit private historical sources JSON map"
        )
    run.add_argument("--skip-stage", action="store_true")
    run.add_argument("--evidence", type=Path, help="Required to propose a new wave")
    run.add_argument("--max-combo-candidates", type=_positive, default=2500)
    run.add_argument("--top-k-combos", type=_positive, default=300)

    extract = command(
        "extract-semantics", "Run Tier 1 repeatability gate and gated backfill"
    )
    verify = command(
        "verify-combos",
        "Run Tier 2 on at most 300 Stage 0 finalists including controls",
    )
    for p in (extract, verify):
        p.add_argument(
            "--paid", action="store_true", help="Explicitly allow capped provider calls"
        )
        p.add_argument("--run-id", help="Stable ledger run identifier. Reuse on resume")
    verify.add_argument("--evidence", type=Path, help="Screen for the next prospective wave")
    verify.add_argument(
        "--development-panel",
        type=_panel_size,
        help="Verify up to 100 shortlisted development combinations in isolation",
    )
    scope = extract.add_mutually_exclusive_group()
    scope.add_argument("--pilot-only", action="store_true")
    scope.add_argument(
        "--development-panel",
        type=_panel_size,
        help="Extract a development-only panel without publishing catalog semantics",
    )
    scope.add_argument(
        "--embeddings-only",
        action="store_true",
        help="Stop after gated embedding backfill",
    )
    extract.add_argument("--max-atoms", type=_positive)
    extract.add_argument("--batch-size", type=_positive, default=16)
    extract.add_argument("--concurrency", type=_positive, default=4)
    command(
        "propose-baseline",
        "Stage only a fixed Discover and random baseline without grade training",
    )
    for name in ("register-discover", "observe-discover"):
        op = command(name, "Bind E's private first-page evidence offline")
        op.add_argument("--evidence", type=Path, required=True)
    handoff = command(
        "check-handoff", "Recheck eligibility and display before E offers"
    )
    handoff.add_argument("--batch", type=int, choices=range(1, 6), required=True)
    handoff.add_argument("--blind", type=Path, required=True)
    freeze = command(
        "freeze-batch", "Freeze an approved prospective plan for E without publication"
    )
    freeze.add_argument("--batch", type=int, choices=range(1, 6), required=True)
    freeze.add_argument("--plan", type=Path, required=True)
    evaluate = command(
        "evaluate",
        "Run development benchmarks or join a returned batch to frozen predictions",
    )
    group = evaluate.add_mutually_exclusive_group()
    group.add_argument("--batch", type=int, choices=range(1, 6))
    group.add_argument("--benchmark", choices=("all", *_BENCHMARKS), default="all")
    evaluate.add_argument("--grades", type=Path)
    for p in (evaluate, run, build):
        p.add_argument(
            "--grader-file",
            type=Path,
            help="Private one-line grader ID for historical analysis",
        )
    for p in (evaluate, run):
        p.add_argument("--max-haystack", type=_positive, default=20000)
    for p in (evaluate, run, extract, verify):
        p.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    if args.cmd == "extract-semantics" and args.development_panel and args.max_atoms:
        parser.error("Specify panel size with --development-panel only")
    if args.cmd == "evaluate" and args.batch and args.grader_file:
        parser.error("Prospective grading uses the frozen assignment identity")
    if args.cmd == "evaluate" and bool(args.batch) != bool(args.grades):
        parser.error("Prospective evaluation requires both --batch and --grades")
    return args


def _dispatch(args: argparse.Namespace) -> dict:
    if args.cmd == "resume-proposal":
        from .stage_batches import resume_proposal

        with writer(args.out_dir) as (db, conn):
            return resume_proposal(conn, db.parent, args.batch)
    if args.cmd == "propose-fresh":
        from .competitive import selection_input
        from .prospective import _read

        evidence = _read(_private_file(args.evidence))
        selection_input(evidence)
        with writer(args.out_dir) as (db, conn):
            return stage(
                conn,
                args.cmd,
                lambda: _propose(
                    db,
                    conn,
                    top_k_combos=300,
                    max_combo_candidates=300,
                    grader_id=_grader(args.grader_file),
                    fresh_evidence=evidence,
                ),
            )
    if args.cmd == "status":
        return status(args.out_dir)
    if args.cmd == "prepare":
        return prepare(
            args.catalog,
            args.out_dir,
            as_of_iso=args.as_of,
            sources=args.sources,
            prior_warehouse=args.prior_warehouse,
            grader_id=_grader(args.grader_file),
        )
    if args.cmd == "run-all":
        from .prospective import _read

        return run_all(
            args.catalog,
            args.out_dir,
            as_of_iso=args.as_of,
            sources=args.sources,
            prior_warehouse=args.prior_warehouse,
            resume=args.resume,
            max_haystack=args.max_haystack,
            skip_stage=args.skip_stage,
            fresh_evidence=_read(_private_file(args.evidence)) if args.evidence else None,
            max_combo_candidates=args.max_combo_candidates,
            grader_id=_grader(args.grader_file),
            top_k_combos=args.top_k_combos,
        )
    if args.cmd == "check-handoff":
        from .prospective import _read
        from .push_to_grade import verify_handoff

        with writer(args.out_dir) as (db, conn), conn:
            conn.execute("BEGIN")
            return verify_handoff(conn, args.batch, _read(_private_file(args.blind)))
    if args.cmd in ("register-discover", "observe-discover"):
        from .discover_observation import register, observe

        operation = register if args.cmd == "register-discover" else observe
        file = _private_file(args.evidence)
        with writer(args.out_dir) as (db, conn):
            return stage(conn, args.cmd, lambda: operation(db, file))
    if args.cmd == "propose-baseline":
        with writer(args.out_dir) as (db, conn):
            return stage(conn, args.cmd, lambda: _fixed_baseline(db, conn))
    if args.cmd in ("extract-semantics", "verify-combos"):
        return _provider(args)
    if args.batch:
        freeze = args.cmd == "freeze-batch"
        file = _private_file(args.plan if freeze else args.grades)
        from tools.research_loop.prospective import evaluate_batch, freeze_batch

        with writer(args.out_dir) as (db, conn):

            def run():
                if freeze:
                    return freeze_batch(db, db.parent, batch=args.batch, plan_path=file)
                return evaluate_batch(db, batch=args.batch, grades_path=file)

            return stage(conn, f"{args.cmd}-{args.batch}", run)
    with writer(args.out_dir) as (db, conn):
        return _benchmarks(
            db,
            conn,
            args.benchmark,
            args.max_haystack,
            args.resume,
            _grader(args.grader_file),
        )


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    try:
        result = _dispatch(args)
        # Full benchmark results live in the private warehouse. Do not echo rows, paths or spend.
        if args.cmd == "status":
            summary = result
        elif args.cmd == "verify-combos":
            summary = {
                key: value
                for key, value in result.items()
                if key == "status" or type(value) is int
            }
        elif args.cmd in ("prepare", "run-all") or (
            args.cmd == "evaluate" and not args.batch
        ):
            summary = {
                name: report.get("status", "complete")
                for name, report in result.items()
            }
        else:
            summary = {"status": result.get("status", "complete")}
        print(json.dumps(summary, sort_keys=True))
        return 1 if result.get("status") in ("gate_failed", "failed") else 0
    except (
        ValueError,
        RuntimeError,
        OSError,
        sqlite3.Error,
        ImportError,
        TypeError,
        AssertionError,
        LookupError,
    ) as exc:
        # Third-party errors may include private inputs. Only print our own fixed messages.
        reason = str(exc) if isinstance(exc, StageError) else type(exc).__name__
        print(json.dumps({"status": "blocked", "reason": reason}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
