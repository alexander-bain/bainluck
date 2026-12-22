"""Cloud Gemini enrichment & re-ranking runner for the Bain Luck research loop.

Resumable, spend-capped (`SpendLedger`), strictly non-echoing of secrets:
  1. Loads optional ``.env.local`` (strictly outside git) into ``os.environ``.
  2. Backfills 768-d ``gemini-embedding-001`` vectors into
     ``atom_semantics.embedding_f32`` for all valid standalone markets plus all
     atoms referenced in ``unified_judgments`` (resumes past populated rows).
  3. Re-runs leak-free ``single_cv``, ``characterized_pool_cv``, and ``losco``
     benchmarks using the dense embeddings + stacked ``B2_FunRank_Hashed`` OOF.
  4. Generates balanced Stage-0-filtered combo candidates across ``G1..G5b``
     and runs Tier-2 factual-link verification (``gemini-3.5-flash``) on the
     top shortlist, vetoing false links and re-ranking verified candidates.
  5. Re-stages blinded Batch 1 (50 singles) and Batch 2 (50 verified combos)
     into ``out_dir`` with pre-committed ``prospective_predictions``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
for _p in (str(_REPO_ROOT), str(_BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools.research_loop.combo_engine import generate_and_rank_combinations
from tools.research_loop.eval_harness import (
    run_characterized_pool_cv_benchmark,
    run_losco_89_great_benchmark,
    run_single_cv_benchmark,
)
from tools.research_loop.gemini_adapter import GeminiAdapter, SpendLedger
from tools.research_loop.schema import ComboCandidate, init_warehouse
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


def load_env_file(env_path: Path | None) -> list[str]:
    """Load KEY=VALUE pairs from a private ``.env.local`` without printing values."""
    if env_path is None or not env_path.exists():
        return []
    loaded: list[str] = []
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v
            loaded.append(k)
    return loaded


def _collect_embedding_targets(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Return ``(atom_id, text)`` rows missing ``embedding_f32``."""
    target_ids: set[str] = set()
    for row in conn.execute(
        """
        SELECT atom_id FROM market_atoms
        WHERE book_valid = 1 AND taste_valid = 1
          AND atom_kind IN ('binary_market', 'field_market')
        """
    ):
        target_ids.add(row[0])

    for row in conn.execute(
        "SELECT atom_ids_json, right_atom_ids_json FROM unified_judgments"
    ):
        for col in (row[0], row[1]):
            if not col:
                continue
            try:
                ids = json.loads(col)
                if isinstance(ids, list):
                    for aid in ids:
                        if isinstance(aid, str) and aid:
                            target_ids.add(aid)
            except Exception:
                pass

    if not target_ids:
        return []

    already_embedded: set[str] = set()
    for row in conn.execute(
        "SELECT atom_id FROM atom_semantics WHERE embedding_f32 IS NOT NULL AND length(embedding_f32) > 0"
    ):
        already_embedded.add(row[0])

    missing = sorted(target_ids - already_embedded)
    if not missing:
        return []

    out: list[tuple[str, str]] = []
    chunk = 900
    for i in range(0, len(missing), chunk):
        sub = missing[i : i + chunk]
        ph = ",".join("?" for _ in sub)
        rows = conn.execute(
            f"""
            SELECT atom_id, canonical_proposition, raw_title, category, llm_sport_category
            FROM market_atoms
            WHERE atom_id IN ({ph})
            """,
            sub,
        ).fetchall()
        for aid, canon, raw_t, cat, lcat in rows:
            parts = [str(canon or raw_t or "").strip()]
            if cat:
                parts.append(str(cat).strip())
            if lcat and str(lcat).strip().lower() != str(cat or "").strip().lower():
                parts.append(str(lcat).strip())
            text = " | ".join(p for p in parts if p)
            if text:
                out.append((str(aid), text))
    return out


async def backfill_embeddings(
    warehouse_db: Path,
    ledger: SpendLedger,
    *,
    model: str = "gemini-embedding-001",
    output_dim: int = 768,
    batch_size: int = 100,
    concurrency: int = 8,
    limit: int | None = None,
) -> dict[str, Any]:
    """Resumable full-catalog embedding backfill into ``atom_semantics.embedding_f32``."""
    conn = sqlite3.connect(str(warehouse_db))
    try:
        targets = _collect_embedding_targets(conn)
    finally:
        conn.close()

    if limit is not None and limit > 0:
        targets = targets[:limit]

    if not targets:
        return {"model": model, "missing_found": 0, "embedded": 0, "skipped_done": True}

    t0 = time.perf_counter()
    adapter = GeminiAdapter(ledger, timeout_seconds=45.0, max_retries=3)
    chunks = [targets[i : i + batch_size] for i in range(0, len(targets), batch_size)]
    sem = asyncio.Semaphore(max(1, concurrency))
    pending_writes: list[tuple[bytes, str]] = []
    embedded_total = 0
    errors = 0
    write_lock = asyncio.Lock()

    def _flush_batch(rows: list[tuple[bytes, str]]) -> None:
        if not rows:
            return
        wconn = sqlite3.connect(str(warehouse_db))
        try:
            wconn.executemany(
                """
                INSERT INTO atom_semantics (atom_id, model_version, embedding_f32)
                VALUES (?, 'emb_only', ?)
                ON CONFLICT(atom_id) DO UPDATE SET embedding_f32 = excluded.embedding_f32
                """,
                [(aid, blob) for blob, aid in rows],
            )
            wconn.commit()
        finally:
            wconn.close()

    async def _run_chunk(idx: int, chunk: list[tuple[str, str]]) -> None:
        nonlocal embedded_total, errors
        texts = [t for _, t in chunk]
        async with sem:
            try:
                blobs = await adapter.embed_atoms_batch(
                    texts,
                    model=model,
                    output_dim=output_dim,
                    batch_size=len(chunk),
                )
            except Exception as exc:
                errors += 1
                print(f"  [emb chunk {idx}/{len(chunks)}] ERROR: {exc}", flush=True)
                return
        async with write_lock:
            for (aid, _), blob in zip(chunk, blobs):
                pending_writes.append((blob, aid))
                embedded_total += 1
            if len(pending_writes) >= 1000:
                _flush_batch(pending_writes)
                pending_writes.clear()
                dt = time.perf_counter() - t0
                print(
                    f"  [emb] {embedded_total:,}/{len(targets):,} written ({dt:.1f}s)",
                    flush=True,
                )

    await asyncio.gather(*(_run_chunk(i + 1, ch) for i, ch in enumerate(chunks)))
    if pending_writes:
        _flush_batch(pending_writes)
        pending_writes.clear()

    return {
        "model": model,
        "output_dim": output_dim,
        "missing_found": len(targets),
        "embedded": embedded_total,
        "errors": errors,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


async def verify_and_rerank_combos(
    combos: list[ComboCandidate],
    ledger: SpendLedger,
    *,
    model: str = "gemini-3.5-flash",
    concurrency: int = 8,
) -> tuple[list[ComboCandidate], dict[str, Any]]:
    """Run Tier-2 factual-link & editorial verifier across shortlisted combos."""
    if not combos:
        return [], {"checked": 0, "kept": 0, "vetoed": 0}

    payloads = [
        {
            "combo_id": c.combo_id,
            "prompt": c.prompt,
            "bridge_reason": c.bridge_reason,
            "titles": list(c.titles),
            "probabilities": list(c.probabilities),
        }
        for c in combos
    ]
    t0 = time.perf_counter()
    adapter = GeminiAdapter(ledger, timeout_seconds=45.0, max_retries=2)
    verdicts = await adapter.verify_shortlist_combinations(
        payloads, model=model, concurrency=concurrency
    )
    by_id = {v["combo_id"]: v for v in verdicts}

    kept: list[ComboCandidate] = []
    veto_reasons: Counter[str] = Counter()
    kept_by_gen: Counter[str] = Counter()
    vetoed_by_gen: Counter[str] = Counter()

    for c in combos:
        v = by_id.get(c.combo_id)
        if v is None:
            continue
        if not v.get("truth_valid"):
            vetoed_by_gen[c.generator] += 1
            reason = str(v.get("false_link_reason") or "truth_invalid")[:120]
            veto_reasons[reason] += 1
            continue
        snap = float(v.get("connection_snap") or 0.0) / 4.0
        humor = float(v.get("humor_or_irony") or 0.0) / 4.0
        lift = float(v.get("emergent_lift") or 0.0) / 4.0
        play = float(v.get("playability") or 0.0) / 4.0
        v_score = 0.25 * snap + 0.15 * humor + 0.30 * lift + 0.30 * play
        blended_score = round(0.45 * c.score + 0.55 * v_score, 5)
        new_feats = dict(c.feature_dict)
        new_feats.update(
            {
                "tier2_snap": round(snap * 4.0, 2),
                "tier2_humor": round(humor * 4.0, 2),
                "tier2_lift": round(lift * 4.0, 2),
                "tier2_play": round(play * 4.0, 2),
                "tier2_score": round(v_score, 4),
            }
        )
        kept.append(
            replace(
                c,
                score=blended_score,
                synergy_score=round(0.45 * c.synergy_score + 0.55 * v_score, 5),
                feature_dict=new_feats,
            )
        )
        kept_by_gen[c.generator] += 1

    kept.sort(key=lambda c: (-c.score, -c.w1_score, c.combo_id))
    stats = {
        "model": model,
        "checked": len(combos),
        "kept": len(kept),
        "vetoed": len(combos) - len(kept),
        "kept_by_generator": dict(sorted(kept_by_gen.items())),
        "vetoed_by_generator": dict(sorted(vetoed_by_gen.items())),
        "sample_veto_reasons": veto_reasons.most_common(12),
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }
    return kept, stats


def _spend_snapshot(warehouse_db: Path) -> dict[str, Any]:
    conn = sqlite3.connect(str(warehouse_db))
    try:
        rows = conn.execute(
            """
            SELECT task, model, COUNT(*),
                   SUM(COALESCE(charged_micros, reserved_micros))
            FROM spend_ledger
            WHERE status IN ('settled', 'reserved')
            GROUP BY task, model
            ORDER BY task, model
            """
        ).fetchall()
    finally:
        conn.close()
    total_micros = sum(int(r[3] or 0) for r in rows)
    return {
        "total_usd": round(total_micros / 1_000_000.0, 4),
        "breakdown": [
            {
                "task": r[0],
                "model": r[1],
                "calls": int(r[2]),
                "usd": round(int(r[3] or 0) / 1_000_000.0, 4),
            }
            for r in rows
        ],
    }


def _select_balanced_shortlist(
    combos: list[ComboCandidate], *, per_gen_max: int = 40, total_max: int = 200
) -> list[ComboCandidate]:
    by_gen: dict[str, list[ComboCandidate]] = defaultdict(list)
    for c in combos:
        by_gen[c.generator].append(c)
    out: list[ComboCandidate] = []
    seen: set[str] = set()
    for gen in sorted(by_gen):
        for c in by_gen[gen][:per_gen_max]:
            if c.combo_id not in seen and len(out) < total_max:
                out.append(c)
                seen.add(c.combo_id)
    for c in combos:
        if len(out) >= total_max:
            break
        if c.combo_id not in seen:
            out.append(c)
            seen.add(c.combo_id)
    return out


async def run_enrichment(
    out_dir: Path,
    *,
    env_file: Path | None = None,
    embed_model: str = "gemini-embedding-001",
    verify_model: str = "gemini-3.5-flash",
    per_run_cap_usd: float = 15.0,
    daily_cap_usd: float = 25.0,
    max_combos_verify: int = 200,
    skip_embed: bool = False,
    skip_verify: bool = False,
) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    if env_file is None:
        env_file = out_dir / ".env.local"
    loaded_keys = load_env_file(env_file)
    print(f"Loaded env keys: {loaded_keys}", flush=True)

    warehouse_db = out_dir / "research_warehouse.sqlite"
    if not warehouse_db.exists():
        raise FileNotFoundError(f"Warehouse DB not found: {warehouse_db}")

    ledger = SpendLedger(
        warehouse_db,
        per_run_cap_usd=per_run_cap_usd,
        daily_cap_usd=daily_cap_usd,
    )
    summary: dict[str, Any] = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "warehouse_db": str(warehouse_db),
    }

    if not skip_embed:
        print(f"=== Pass A: Full-catalog dense embeddings ({embed_model}, 768-d) ===", flush=True)
        emb_stats = await backfill_embeddings(
            warehouse_db, ledger, model=embed_model, output_dim=768, batch_size=100, concurrency=8
        )
        summary["embeddings"] = emb_stats
        print(json.dumps(emb_stats, indent=2), flush=True)

    print("=== Re-running leak-free CV & LOSCO with dense embeddings + B2 OOF stack ===", flush=True)
    t0 = time.perf_counter()
    cv_report = run_single_cv_benchmark(warehouse_db, include_sealed=False, save_to_db=True)
    pool_cv_report = run_characterized_pool_cv_benchmark(
        warehouse_db, include_sealed=False, save_to_db=True
    )
    losco_report = run_losco_89_great_benchmark(
        warehouse_db, max_haystack=20000, save_to_db=True
    )
    summary["single_cv"] = cv_report
    summary["characterized_pool_cv"] = pool_cv_report
    summary["losco"] = losco_report
    print(f"  Benchmarks done in {time.perf_counter()-t0:.1f}s", flush=True)
    for m, d in (cv_report.get("models") or {}).items():
        po = d["pooled_oof"]
        print(
            f"  [single_cv] {m:24s} G@20={po['great_at_20']:2d} Dull@20={po['dull_at_20']:2d} "
            f"AUC_all={po['roc_auc_great_vs_all']:.3f} AUC_gk={po['roc_auc_great_vs_keep']:.3f}",
            flush=True,
        )
    for m, d in (losco_report.get("models") or {}).items():
        print(
            f"  [losco]     {m:24s} med_rank={d['median_rank']:7.1f} "
            f"R@100={d['recall_at_100']*100:5.2f}% R@500={d['recall_at_500']*100:5.2f}%",
            flush=True,
        )

    print("=== Scoring full non-sealed catalog with E1 (dense + B2 OOF stack) ===", flush=True)
    conn = init_warehouse(warehouse_db)
    try:
        dataset = load_training_dataset(conn, include_sealed=False)
        train_items = dataset["items"]
        pairwise_pairs = dataset["pairs"]
        catalog_items = fetch_catalog_atoms(
            conn, book_valid_only=True, taste_valid_only=True, include_sealed=False
        )
        standalone_items = [
            it for it in catalog_items if it.atom_kind in ("binary_market", "field_market")
        ]
        populate_discover_rank_pcts(standalone_items)

        models = {
            "B0_Random": B0_Random(),
            "B1_Discover_Incumbent": B1_Discover_Incumbent(),
            "B2_FunRank_Hashed": B2_FunRank_Hashed(),
            "E1_SingleStack": E1_SingleStack(
                mode="two_head_bt", use_cached_traits=False, use_b2_oof_stack=True
            ),
        }
        single_rankings: dict[str, list[dict[str, Any]]] = {}
        e1_score_map: dict[str, float] = {}
        for mname, model in models.items():
            model.fit(train_items, pairwise_pairs)
            preds = model.predict(standalone_items)
            by_id = {it.atom_id: it for it in standalone_items}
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
    finally:
        conn.close()

    print("=== Generating Stage-0 combinations & running Tier-2 verifier ===", flush=True)
    raw_combos = generate_and_rank_combinations(
        warehouse_db,
        max_candidates=2500,
        top_k=320,
        single_scores=e1_score_map,
    )
    shortlist = _select_balanced_shortlist(raw_combos, per_gen_max=40, total_max=max_combos_verify)
    if skip_verify:
        final_combos = shortlist
        summary["tier2_verify"] = {"skipped": True, "count": len(final_combos)}
    else:
        final_combos, verify_stats = await verify_and_rerank_combos(
            shortlist, ledger, model=verify_model, concurrency=8
        )
        summary["tier2_verify"] = verify_stats
        print(json.dumps(verify_stats, indent=2), flush=True)

    print("=== Re-staging Batch 1 (50 Singles) & Batch 2 (50 Verified Combos) ===", flush=True)
    stage_summary = stage_batches_1_and_2(
        warehouse_db,
        out_dir,
        single_rankings=single_rankings,
        combo_candidates=final_combos,
    )
    summary["staged_batches"] = stage_summary
    summary["spend"] = _spend_snapshot(warehouse_db)
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()

    out_path = out_dir / "enrich_summary.json"
    out_path.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"SPEND: {json.dumps(summary['spend'])}", flush=True)
    print(f"DONE. Wrote {out_path}", flush=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--env-file", type=Path, default=None)
    p.add_argument("--embed-model", default="gemini-embedding-001")
    p.add_argument("--verify-model", default="gemini-3.5-flash")
    p.add_argument("--per-run-cap-usd", type=float, default=15.0)
    p.add_argument("--daily-cap-usd", type=float, default=25.0)
    p.add_argument("--max-combos-verify", type=int, default=200)
    p.add_argument("--skip-embed", action="store_true")
    p.add_argument("--skip-verify", action="store_true")
    args = p.parse_args(argv)
    asyncio.run(
        run_enrichment(
            args.out_dir,
            env_file=args.env_file,
            embed_model=args.embed_model,
            verify_model=args.verify_model,
            per_run_cap_usd=args.per_run_cap_usd,
            daily_cap_usd=args.daily_cap_usd,
            max_combos_verify=args.max_combos_verify,
            skip_embed=args.skip_embed,
            skip_verify=args.skip_verify,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
