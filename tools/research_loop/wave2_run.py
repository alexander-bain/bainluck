"""Wave 2 end-to-end cloud runner (completely resumable, SpendLedger-metered).

Executes:
  1. Re-extract deterministic semantics (fixes ``hours engaged``) preserving embeddings.
  2. Complete remaining 768-d ``gemini-embedding-001`` vectors (concurrency=3).
  3. 200-atom repeatability check via batched ``gemini-3.5-flash-lite`` rubric.
  4. Batched continuous psychometrics over all judged + top candidate atoms.
  5. Re-evaluate leak-free ``single_cv`` & ``losco`` with 100% dense embeddings +
     stacked ``B2_FunRank_Hashed`` OOF + Wave 1 prospective labels.
  6. Generate clean Stage-0 combos + ``G6_llm_scout`` creative pairs via
     ``gemini-3.5-flash``, verify top shortlist, train ``E2_ComboRanker v1`` on
     the 50 live Batch 2 grades, and re-rank.
  7. Stage & push Wave 2 (150 fresh cards across 3 batches, zero Wave 1 overlap)
     live to ``/grade`` (web + iOS native):
       - ``label-drafts-research-singles-02`` (50 fresh singles, E1 v2)
       - ``label-drafts-research-combos-02``  (50 fresh combos, E2 v1 + G6)
       - ``label-drafts-research-synergy-03`` (50 component singles for synergy proof)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
for _p in (str(_REPO_ROOT), str(_BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools.research_loop.combo_engine import (
    E2_ComboRanker,
    _atom_fam,
    _load_valid_atoms,
    _sanitize_copy,
    generate_and_rank_combinations,
)
from tools.research_loop.enrich_cloud import (
    _select_balanced_shortlist,
    _spend_snapshot,
    backfill_embeddings,
    load_env_file,
    verify_and_rerank_combos,
)
from tools.research_loop.eval_harness import (
    run_characterized_pool_cv_benchmark,
    run_losco_89_great_benchmark,
    run_single_cv_benchmark,
)
from tools.research_loop.frame_extractor import populate_atom_semantics
from tools.research_loop.gemini_adapter import (
    GeminiAdapter,
    SpendLedger,
    _extract_json_payload,
    verify_repeatability_200,
)
from tools.research_loop.push_to_grade import (
    DEFAULT_API_BASE,
    _CATEGORY_PRETTY,
    _clip,
    _import_one,
    _strip_pct,
    validate_payload,
)
from tools.research_loop.schema import ComboCandidate, init_warehouse, sha256_json, sha256_text
from tools.research_loop.single_engine import (
    B0_Random,
    B1_Discover_Incumbent,
    B2_FunRank_Hashed,
    E1_SingleStack,
    fetch_catalog_atoms,
    load_training_dataset,
    populate_discover_rank_pcts,
)
from tools.research_loop.stage_batches import _build_matched_random_controls

W2_SINGLES_ID = "label-drafts-research-singles-02"
W2_COMBOS_ID = "label-drafts-research-combos-02"
W2_SYNERGY_ID = "label-drafts-research-synergy-03"


def _clamp04(val: Any) -> float | None:
    try:
        f = float(val)
        return max(0.0, min(4.0, f))
    except (TypeError, ValueError):
        return None


def _build_batched_rubric_prompt(atoms: list[dict[str, Any]]) -> str:
    lines = [
        f'{i+1}. id="{a["atom_id"]}" | cat="{a.get("macro_domain") or a.get("category") or ""}" | title="{a["raw_title"]}"'
        for i, a in enumerate(atoms)
    ]
    return (
        "Score each prediction market below on continuous 0.0-4.0 scales for an ordinary casual US reader. "
        "Return ONLY a JSON array of objects, one per market, with exact keys:\n"
        "- atom_id (string, copied exactly)\n"
        "- familiarity_0_4 (0=obscure jargon/minor league, 4=household name)\n"
        "- vivid_scene_0_4 (0=dry spreadsheet number, 4=instantly picturable moment)\n"
        "- turning_point_0_4 (0=routine noise, 4=clear before/after life/world shift)\n"
        "- opposing_reasons_0_4 (0=obvious one-sided, 4=smart people argue both sides)\n"
        "- rooting_interest_0_4 (0=nobody cares, 4=strong emotional/fan pull)\n"
        "- is_arbitrary_line_0_4 (0=natural milestone, 4=arbitrary decimal/spread threshold)\n"
        "- unaided_prior_pct (0..100, intuitive guess before seeing odds)\n\n"
        "Markets:\n" + "\n".join(lines) + "\n"
    )


async def _score_rubric_batches(
    atoms: list[dict[str, Any]],
    adapter: GeminiAdapter,
    *,
    model: str = "gemini-3.5-flash-lite",
    batch_size: int = 25,
    concurrency: int = 4,
) -> dict[str, dict[str, Any]]:
    chunks = [atoms[i : i + batch_size] for i in range(0, len(atoms), batch_size)]
    sem = asyncio.Semaphore(max(1, concurrency))
    results: dict[str, dict[str, Any]] = {}

    async def _one(chunk: list[dict[str, Any]]) -> None:
        prompt = _build_batched_rubric_prompt(chunk)
        async with sem:
            try:
                parsed = await adapter._generate_json(
                    prompt=prompt,
                    task="batched_psychometrics",
                    model=model,
                    est_output_tokens=len(chunk) * 75,
                )
            except Exception as exc:
                print(f"  [rubric chunk err] {exc}", flush=True)
                return
        if isinstance(parsed, dict) and "items" in parsed:
            parsed = parsed["items"]
        if not isinstance(parsed, list):
            return
        for row in parsed:
            if not isinstance(row, dict):
                continue
            aid = str(row.get("atom_id") or "").strip()
            if not aid:
                continue
            results[aid] = {
                "atom_id": aid,
                "familiarity_0_4": _clamp04(row.get("familiarity_0_4")),
                "vivid_scene_0_4": _clamp04(row.get("vivid_scene_0_4")),
                "turning_point_0_4": _clamp04(row.get("turning_point_0_4")),
                "opposing_reasons_0_4": _clamp04(row.get("opposing_reasons_0_4")),
                "rooting_interest_0_4": _clamp04(row.get("rooting_interest_0_4")),
                "is_arbitrary_line_0_4": _clamp04(row.get("is_arbitrary_line_0_4")),
                "unaided_prior_pct": max(0.0, min(100.0, float(row.get("unaided_prior_pct") or 50.0))),
            }

    await asyncio.gather(*(_one(ch) for ch in chunks))
    return results


async def run_batched_repeatability_and_psychometrics(
    warehouse_db: Path,
    ledger: SpendLedger,
    *,
    model: str = "gemini-3.5-flash-lite",
    top_n_candidates: int = 2200,
) -> dict[str, Any]:
    conn = sqlite3.connect(str(warehouse_db))
    conn.row_factory = sqlite3.Row
    try:
        # Gather all judged atom IDs
        judged_ids: set[str] = set()
        for row in conn.execute("SELECT atom_ids_json FROM unified_judgments WHERE target_kind = 'single_atom'"):
            try:
                for aid in json.loads(row[0] or "[]"):
                    if aid:
                        judged_ids.add(str(aid))
            except Exception:
                pass

        # Gather high-value standalone candidate atoms (broad across domains & probabilities)
        cand_rows = conn.execute(
            """
            SELECT m.atom_id, m.raw_title, m.category, s.macro_domain, s.familiarity_score
            FROM market_atoms m
            LEFT JOIN atom_semantics s ON s.atom_id = m.atom_id
            WHERE m.book_valid = 1 AND m.taste_valid = 1
              AND m.atom_kind IN ('binary_market', 'field_market')
            ORDER BY COALESCE(s.familiarity_score, 0) DESC, COALESCE(m.volume_24h, 0) DESC
            LIMIT ?
            """,
            (top_n_candidates,),
        ).fetchall()
        cand_map = {r["atom_id"]: dict(r) for r in cand_rows}

        if judged_ids:
            j_list = sorted(judged_ids)
            for i in range(0, len(j_list), 900):
                sub = j_list[i : i + 900]
                ph = ",".join("?" for _ in sub)
                for r in conn.execute(
                    f"""
                    SELECT m.atom_id, m.raw_title, m.category, s.macro_domain, s.familiarity_score
                    FROM market_atoms m
                    LEFT JOIN atom_semantics s ON s.atom_id = m.atom_id
                    WHERE m.atom_id IN ({ph})
                    """,
                    sub,
                ).fetchall():
                    cand_map[r["atom_id"]] = dict(r)
    finally:
        conn.close()

    all_targets = list(cand_map.values())
    rng = random.Random(20261221)
    rep_sample = rng.sample(all_targets, min(200, len(all_targets)))

    adapter = GeminiAdapter(ledger, timeout_seconds=60.0, max_retries=5)
    t0 = time.perf_counter()
    print(f"  [repeatability] Running 2 independent passes on {len(rep_sample)} atoms ({model})...", flush=True)
    pass_a_map = await _score_rubric_batches(rep_sample, adapter, model=model, batch_size=25, concurrency=4)
    pass_b_map = await _score_rubric_batches(rep_sample, adapter, model=model, batch_size=25, concurrency=4)
    pass_a = list(pass_a_map.values())
    pass_b = list(pass_b_map.values())
    rep_report = verify_repeatability_200(pass_a, pass_b)
    print(f"  [repeatability] Done in {time.perf_counter()-t0:.1f}s (pairs={rep_report.get('paired_atoms')})", flush=True)

    # Now score remaining targets not yet in pass_a_map
    remaining = [a for a in all_targets if a["atom_id"] not in pass_a_map]
    print(f"  [psychometrics] Scoring {len(remaining)} additional atoms ({model})...", flush=True)
    t1 = time.perf_counter()
    more_map = await _score_rubric_batches(remaining, adapter, model=model, batch_size=25, concurrency=4)
    all_scores = {**more_map, **pass_a_map}
    print(f"  [psychometrics] Scored {len(all_scores)}/{len(all_targets)} in {time.perf_counter()-t1:.1f}s", flush=True)

    # Write continuous 0..4 scores into atom_semantics (preserving embeddings & deterministic frame slots!)
    wconn = sqlite3.connect(str(warehouse_db))
    try:
        rows_upd = []
        for aid, s in all_scores.items():
            rows_upd.append(
                (
                    s["familiarity_0_4"],
                    s["vivid_scene_0_4"],
                    s["turning_point_0_4"],
                    s["opposing_reasons_0_4"],
                    s["rooting_interest_0_4"],
                    s["is_arbitrary_line_0_4"],
                    round(s["unaided_prior_pct"] / 100.0, 4),
                    json.dumps(s, sort_keys=True),
                    aid,
                )
            )
        wconn.executemany(
            """
            UPDATE atom_semantics SET
                familiarity_score = COALESCE(?, familiarity_score),
                vivid_scene_score = COALESCE(?, vivid_scene_score),
                turning_point_score = COALESCE(?, turning_point_score),
                opposing_reasons_score = COALESCE(?, opposing_reasons_score),
                rooting_interest_score = COALESCE(?, rooting_interest_score),
                is_arbitrary_line = COALESCE(?, is_arbitrary_line),
                unaided_prior_p = COALESCE(?, unaided_prior_p),
                cached_8_traits_json = ?
            WHERE atom_id = ?
            """,
            rows_upd,
        )
        wconn.commit()
    finally:
        wconn.close()

    return {
        "model": model,
        "target_count": len(all_targets),
        "scored_count": len(all_scores),
        "repeatability_200": rep_report,
    }


async def scout_g6_combinations_llm(
    warehouse_db: Path,
    ledger: SpendLedger,
    *,
    model: str = "gemini-3.5-flash",
    n_slices: int = 3,
) -> list[dict[str, Any]]:
    """Propose creative, unexpected cross-domain G6 juxtapositions via Gemini."""
    conn = sqlite3.connect(str(warehouse_db))
    conn.row_factory = sqlite3.Row
    try:
        atoms = _load_valid_atoms(conn)
    finally:
        conn.close()

    # Curate lively cross-domain ingredients across domains & probability bands
    pool = [
        a for a in atoms
        if _atom_fam(a) >= 2.8
        and a.get("atom_kind") in ("binary_market", "field_market")
        and 0.005 <= float(a.get("p_market") or 0.5) <= 0.90
    ]
    by_dom: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in pool:
        by_dom[a.get("macro_domain") or "other"].append(a)
    for d in by_dom:
        by_dom[d].sort(key=lambda x: (-_atom_fam(x), -float(x.get("volume_24h") or 0.0)))

    rng = random.Random(2026122199)
    adapter = GeminiAdapter(ledger, timeout_seconds=60.0, max_retries=3)
    proposals: list[dict[str, Any]] = []

    for sl in range(n_slices):
        menu: list[dict[str, Any]] = []
        for d in sorted(by_dom):
            chunk = by_dom[d][sl * 10 : (sl + 1) * 10 + 4]
            if len(chunk) < 6:
                chunk = by_dom[d][:12]
            menu.extend(chunk)
        rng.shuffle(menu)
        menu = menu[:55]
        lines = [
            f'- id="{a["atom_id"]}" | {a["raw_title"]} (p={float(a["p_market"])*100:.1f}%, dom={a.get("macro_domain")})'
            for a in menu
        ]
        prompt = (
            "You are a brilliant, witty consumer editor inventing unforgettable prediction-market combinations.\n"
            "From the list below, propose 10 surprising, hilarious, ironic, or unexpectedly difficult pairs "
            "(2 distinct markets per pair) that become FAR more fun together than alone.\n"
            "Rules:\n"
            "- Use ONLY exact atom_ids from the list below.\n"
            "- NEVER pair two variants of the same event or two routine sports stats.\n"
            "- Favor sharp cross-world contrast, vivid imagery, irony, or shockingly close probabilities.\n"
            "Return ONLY a JSON array of objects with keys: atom_ids (list of 2 strings), bridge_reason (1 crisp sentence).\n\n"
            "Catalog slice:\n" + "\n".join(lines) + "\n"
        )
        try:
            parsed = await adapter._generate_json(
                prompt=prompt,
                task="g6_llm_scout",
                model=model,
                est_output_tokens=1100,
            )
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict) and isinstance(item.get("atom_ids"), list) and len(item["atom_ids"]) == 2:
                        proposals.append(item)
        except Exception as exc:
            print(f"  [g6 scout slice {sl}] ERROR: {exc}", flush=True)
    return proposals


def _format_single_card(draft_id: str, title: str, domain: str, footer: str, batch_label: str) -> dict[str, Any]:
    raw_cat = domain.replace("_", " ").title()
    return {
        "draft_id": draft_id,
        "card": {
            "prompt_text": _clip(_strip_pct(title), 500),
            "sub_text": _clip(
                "Single market · Would you want to guess how likely this is? "
                "Great = standout / must-play · Keep = solid · Dull = skip · "
                "Fix = good idea, wording issue · Drop = unsuitable.",
                700,
            ),
            "category": _clip(_CATEGORY_PRETTY.get(raw_cat, raw_cat or "Market"), 60),
            "date_line": batch_label,
            "preview_rows": [],
            "footer_note": footer,
        },
    }


def _format_combo_card(draft_id: str, c: ComboCandidate) -> dict[str, Any]:
    members = [_strip_pct(str(t)) for t in c.titles if str(t).strip()]
    if len(members) == 2:
        opt_lines = [f"A) {members[0]}", f"B) {members[1]}"]
    else:
        opt_lines = [f"{i+1}) {m}" for i, m in enumerate(members)]
    sub_text = _clip(
        "\n".join(opt_lines) + "\n\nGrade the pairing as a whole: does putting these together make it fun to play?",
        700,
    )
    return {
        "draft_id": draft_id,
        "card": {
            "prompt_text": _clip(_strip_pct(c.prompt), 500),
            "sub_text": sub_text,
            "category": _clip(_strip_pct(c.headline) or "Combination", 60),
            "date_line": f"Combinations · {len(members)}-way",
            "preview_rows": [],
            "footer_note": (
                "Blind research batch (Wave 2: Combinations). "
                "Great = genuinely delightful pairing · Keep = works · Dull = meh · "
                "Fix = good pairing, wording issue · Drop = bad or broken link."
            ),
        },
    }


async def run_wave2(
    data_dir: Path,
    *,
    api_base: str = DEFAULT_API_BASE,
    skip_embed: bool = False,
    skip_psychometrics: bool = False,
    push_live: bool = True,
) -> dict[str, Any]:
    data_dir = data_dir.resolve()
    loaded = load_env_file(data_dir / ".env.local")
    print(f"Loaded env keys: {loaded}", flush=True)
    warehouse_db = data_dir / "research_warehouse.sqlite"
    ledger = SpendLedger(warehouse_db, per_run_cap_usd=20.0, daily_cap_usd=35.0)
    summary: dict[str, Any] = {"started_at": datetime.now(timezone.utc).isoformat()}

    # 1. Re-run deterministic semantics (fixes "hours engaged"), preserving embeddings & traits
    print("=== Step 1: Refresh det_frame_v1 (hours engaged fix, preserving embeddings) ===", flush=True)
    frame_rep = populate_atom_semantics(warehouse_db, overwrite_deterministic_only=True)
    summary["frames_refresh"] = {"written": frame_rep.get("written"), "macro_domains": frame_rep.get("macro_domains")}

    # 2. Complete remaining 768-d gemini-embedding-001 vectors gently
    if not skip_embed:
        print("=== Step 2: Finish remaining 768-d gemini-embedding-001 vectors (concurrency=3) ===", flush=True)
        emb_stats = await backfill_embeddings(
            warehouse_db,
            ledger,
            model="gemini-embedding-001",
            output_dim=768,
            batch_size=100,
            concurrency=3,
        )
        summary["embeddings_wave2"] = emb_stats
        print(json.dumps(emb_stats, indent=2), flush=True)

    # 3. 200-atom repeatability + batched continuous psychometrics over judged + top 2200
    if not skip_psychometrics:
        print("=== Step 3: 200-atom repeatability + batched psychometrics (gemini-3.5-flash-lite) ===", flush=True)
        psych_stats = await run_batched_repeatability_and_psychometrics(
            warehouse_db, ledger, model="gemini-3.5-flash-lite", top_n_candidates=2200
        )
        summary["psychometrics_wave2"] = psych_stats
        print(json.dumps({
            "scored_count": psych_stats["scored_count"],
            "repeatability_fields": {
                k: {kk: vv for kk, vv in v.items() if kk in ("spearman_rho", "qwk", "admitted")}
                for k, v in (psych_stats["repeatability_200"].get("fields") or {}).items()
            },
        }, indent=2), flush=True)

    # 4. Re-evaluate leak-free CV & LOSCO with full embeddings + B2 OOF + Wave 1 labels
    print("=== Step 4: Re-running leak-free CV & LOSCO (E1 v2) ===", flush=True)
    cv_rep = run_single_cv_benchmark(warehouse_db, include_sealed=False, save_to_db=True)
    losco_rep = run_losco_89_great_benchmark(warehouse_db, max_haystack=20000, save_to_db=True)
    summary["single_cv_v2"] = {
        m: {k: d["pooled_oof"][k] for k in ("great_at_20", "great_or_keep_at_20", "dull_at_20", "roc_auc_great_vs_all", "roc_auc_great_vs_keep", "brier_great")}
        for m, d in (cv_rep.get("models") or {}).items()
    }
    summary["losco_v2"] = losco_rep.get("models")
    print(json.dumps(summary["single_cv_v2"], indent=2), flush=True)
    print(json.dumps(summary["losco_v2"], indent=2), flush=True)

    # 5. Fit E1 v2 on all non-sealed training data (now including Wave 1 live Batch 1!)
    print("=== Step 5: Fitting E1 v2 & scoring non-sealed catalog ===", flush=True)
    conn = init_warehouse(warehouse_db)
    try:
        dataset = load_training_dataset(conn, include_sealed=False)
        train_items = dataset["items"]
        pairs = dataset["pairs"]
        cat_items = fetch_catalog_atoms(conn, book_valid_only=True, taste_valid_only=True, include_sealed=False)
        standalone = [it for it in cat_items if it.atom_kind in ("binary_market", "field_market")]
        populate_discover_rank_pcts(standalone)
        print(f"  Training E1 v2 on {len(train_items)} founder records; scoring {len(standalone)} standalone markets", flush=True)

        m_b0 = B0_Random().fit(train_items, pairs)
        m_b1 = B1_Discover_Incumbent().fit(train_items, pairs)
        m_b2 = B2_FunRank_Hashed().fit(train_items, pairs)
        m_e1 = E1_SingleStack(mode="two_head_bt", use_cached_traits=False, use_b2_oof_stack=True).fit(train_items, pairs)

        by_id = {it.atom_id: it for it in standalone}
        rankings: dict[str, list[dict[str, Any]]] = {}
        e1_score_map: dict[str, float] = {}
        for name, mdl in (("B0_Random", m_b0), ("B1_Discover_Incumbent", m_b1), ("B2_FunRank_Hashed", m_b2), ("E1_SingleStack", m_e1)):
            preds = mdl.predict(standalone)
            rows = []
            for p in preds:
                it = by_id[p.atom_id]
                rows.append({
                    "atom_id": p.atom_id,
                    "title": it.raw_title,
                    "macro_domain": it.macro_domain or "",
                    "predicate_family": it.predicate_family or "",
                    "story_cluster_id": it.story_cluster_id,
                    "alias_subject_id": it.alias_subject_id,
                    "twin_equivalence_id": it.twin_equivalence_id,
                    "old_1450_eligible": it.old_1450_eligible,
                    "p_market": it.p_market,
                    "volume_24h": it.volume_24h,
                    "discover_rank": it.discover_rank,
                    "utility_score": p.utility_score,
                    "p_playable": p.p_playable,
                    "p_great": p.p_great,
                    "predicted_grade": p.predicted_grade,
                })
            rows.sort(key=lambda r: (-r["utility_score"], r["atom_id"]))
            for idx, r in enumerate(rows, 1):
                r["rank"] = idx
            rankings[name] = rows
            if name == "E1_SingleStack":
                e1_score_map = {r["atom_id"]: float(r["utility_score"]) for r in rows}
    finally:
        conn.close()

    # Load Wave 1 keys so Wave 2 is 100% FRESH material!
    w1_s_keys = json.loads((data_dir / "batch_1_singles_private_key.json").read_text())["entries"]
    w1_c_keys = json.loads((data_dir / "batch_2_combos_private_key.json").read_text())["entries"]
    seen_atoms = {e["atom_id"] for e in w1_s_keys}
    seen_combos = {e["combo_id"] for e in w1_c_keys}
    seen_clusters = {by_id[a].story_cluster_id for a in seen_atoms if a in by_id}

    # 6. Scout G6 creative combinations + generate clean Stage-0 combos + Tier-2 verify
    print("=== Step 6: G6 LLM Scout + clean Stage-0 generation + Tier-2 verify ===", flush=True)
    g6_props = await scout_g6_combinations_llm(warehouse_db, ledger, model="gemini-3.5-flash", n_slices=3)
    print(f"  [g6 scout] Proposed {len(g6_props)} raw pairs", flush=True)
    raw_combos = generate_and_rank_combinations(
        warehouse_db,
        max_candidates=3000,
        top_k=400,
        single_scores=e1_score_map,
        g6_proposals=g6_props,
    )
    fresh_combos = [c for c in raw_combos if c.combo_id not in seen_combos]
    shortlist = _select_balanced_shortlist(fresh_combos, per_gen_max=40, total_max=220)
    verified_combos, verify_stats = await verify_and_rerank_combos(
        shortlist, ledger, model="gemini-3.5-flash", concurrency=6
    )
    summary["g6_raw_proposed"] = len(g6_props)
    summary["tier2_verify_wave2"] = verify_stats
    print(json.dumps(verify_stats, indent=2), flush=True)

    # 7. Fit supervised E2_ComboRanker v1 on the 50 real Batch 2 grades!
    print("=== Step 7: Fitting supervised E2_ComboRanker v1 on live Batch 2 grades ===", flush=True)
    b2_labeled = json.loads((data_dir / "batch_2_combos_labeled.json").read_text())
    e2_ranker = E2_ComboRanker(l2=2.5)
    e2_fit = e2_ranker.fit(b2_labeled)
    summary["e2_combo_ranker_fit"] = e2_fit
    print(json.dumps(e2_fit, indent=2), flush=True)
    reranked_combos = e2_ranker.rerank(verified_combos, alpha=0.50)

    # 8. Select Wave 2 Batch A: 50 fresh singles (max 2 per non-general predicate_family!)
    rng = random.Random(20261222)
    used_a = set(seen_atoms)
    used_cl = set(seen_clusters)
    used_subj: set[str] = set()
    pred_cnt: Counter[str] = Counter()
    w2_singles: list[dict[str, Any]] = []

    def _can_s(r: dict[str, Any], *, enforce_pred_cap: bool = True, allow_seen_cl: bool = False) -> bool:
        aid = r["atom_id"]
        if aid in used_a:
            return False
        if not allow_seen_cl and r["story_cluster_id"] in used_cl:
            return False
        subj = r.get("alias_subject_id") or ""
        if subj and subj in used_subj:
            return False
        pf = (r.get("predicate_family") or "").strip().lower()
        if enforce_pred_cap and pf and pf not in ("general", "sports_general") and pred_cnt[pf] >= 2:
            return False
        return True

    def _take_s(r: dict[str, Any], arm: str, prop: float) -> None:
        used_a.add(r["atom_id"])
        used_cl.add(r["story_cluster_id"])
        if r.get("alias_subject_id"):
            used_subj.add(r["alias_subject_id"])
        pf = (r.get("predicate_family") or "").strip().lower()
        if pf and pf not in ("general", "sports_general"):
            pred_cnt[pf] += 1
        w2_singles.append({**r, "acquisition_arm": arm, "sampling_propensity": round(max(0.001, min(1.0, prop)), 5)})

    # 20 exploit_e1_v2
    for r in rankings["E1_SingleStack"]:
        if len(w2_singles) >= 20:
            break
        if _can_s(r, enforce_pred_cap=True):
            _take_s(r, "exploit_e1_v2", 20.0 / 50.0)
    # 12 blind_spot_sleeper_v2 (old_1450==0 or discover_rank > 200)
    taken_sl = 0
    for r in rankings["E1_SingleStack"]:
        if taken_sl >= 12:
            break
        if (r["old_1450_eligible"] == 0 or (r["discover_rank"] or 99999) > 200) and _can_s(r, enforce_pred_cap=True):
            _take_s(r, "blind_spot_sleeper_v2", 12.0 / 5000.0)
            taken_sl += 1
    # 8 disagreement_uncertainty_v2
    b2_rmap = {r["atom_id"]: r["rank"] for r in rankings["B2_FunRank_Hashed"]}
    disag = sorted(rankings["E1_SingleStack"], key=lambda r: -abs(r["rank"] - b2_rmap.get(r["atom_id"], 99999)))
    taken_dg = 0
    for r in disag:
        if taken_dg >= 8:
            break
        if _can_s(r, enforce_pred_cap=False):
            _take_s(r, "disagreement_uncertainty_v2", 8.0 / 5000.0)
            taken_dg += 1
    # 5 discover_incumbent
    taken_di = 0
    for r in rankings["B1_Discover_Incumbent"]:
        if taken_di >= 5:
            break
        if _can_s(r, enforce_pred_cap=False):
            _take_s(r, "discover_incumbent", 5.0 / 40.0)
            taken_di += 1
    # 5 random_control
    pool_rnd = list(rankings["B0_Random"])
    rng.shuffle(pool_rnd)
    for r in pool_rnd:
        if len(w2_singles) >= 50:
            break
        if _can_s(r, enforce_pred_cap=False, allow_seen_cl=True):
            _take_s(r, "random_control", 5.0 / max(1, len(pool_rnd)))
    rng.shuffle(w2_singles)

    # 9. Select Wave 2 Batch B: 50 fresh verified combinations (E2 v1 + G6!)
    by_gen: dict[str, list[ComboCandidate]] = defaultdict(list)
    for c in reranked_combos:
        by_gen[c.generator].append(c)
    w2_combos: list[tuple[ComboCandidate, str, float]] = []
    used_cid: set[str] = set()
    used_catom: Counter[str] = Counter()

    def _take_gen(gen_list: list[ComboCandidate], quota: int, arm: str) -> None:
        taken = 0
        prop = round(min(1.0, quota / max(1, len(gen_list))), 5)
        for max_use in (1, 2, 4):
            for c in gen_list:
                if taken >= quota:
                    return
                if c.combo_id in used_cid:
                    continue
                if any(used_catom[aid] >= max_use for aid in c.atom_ids):
                    continue
                used_cid.add(c.combo_id)
                for aid in c.atom_ids:
                    used_catom[aid] += 1
                w2_combos.append((c, arm, prop))
                taken += 1

    _take_gen(by_gen.get("G1_parallel_family", []) + by_gen.get("G1b_multi_honor", []), 14, "G1_parallel_family")
    _take_gen(by_gen.get("G2_persona_crossroads", []), 14, "G2_persona_crossroads")
    _take_gen(by_gen.get("G5b_longshot_yardstick", []), 8, "G5b_longshot_yardstick")
    _take_gen(by_gen.get("G3_civic_collision", []), 5, "G3_civic_collision")
    _take_gen(by_gen.get("G4_numeric_rhyme", []), 3, "G4_numeric_rhyme")
    _take_gen(by_gen.get("G6_llm_scout", []), 3, "G6_llm_scout")
    # 3 matched_random_control
    wconn = sqlite3.connect(str(warehouse_db))
    wconn.row_factory = sqlite3.Row
    try:
        valid_atoms = _load_valid_atoms(wconn)
    finally:
        wconn.close()
    ctrls = _build_matched_random_controls(valid_atoms, [c for c, _, _ in w2_combos], set(used_cid), rng, n_fam_matched=2, n_prob_matched=1)
    _take_gen(ctrls, 3, "matched_random_control")
    if len(w2_combos) < 50:
        _take_gen(reranked_combos, 50 - len(w2_combos), "backfill")
    rng.shuffle(w2_combos)

    # 10. Select Wave 2 Batch C: 50 ungraded component singles (Synergy Proof — Curriculum Batch 3!)
    syn_atom_map: dict[str, tuple[str, str, str]] = {}  # atom_id -> (title, domain, origin_combo)
    wconn = sqlite3.connect(str(warehouse_db))
    wconn.row_factory = sqlite3.Row
    try:
        all_meta = {
            r["atom_id"]: (r["raw_title"], r["canonical_proposition"], r["atom_kind"], r["macro_domain"] or "")
            for r in wconn.execute(
                "SELECT m.atom_id, m.raw_title, m.canonical_proposition, m.atom_kind, s.macro_domain "
                "FROM market_atoms m LEFT JOIN atom_semantics s ON s.atom_id = m.atom_id"
            ).fetchall()
        }
    finally:
        wconn.close()

    def _add_syn(aid: str, origin: str) -> None:
        if len(syn_atom_map) >= 50 or aid in syn_atom_map or aid in seen_atoms:
            return
        meta = all_meta.get(aid)
        if not meta:
            return
        raw_t, canon_t, kind, dom = meta
        label = canon_t if kind == "field_outcome_leg" else raw_t
        syn_atom_map[aid] = (label, dom, origin)

    for row in b2_labeled:
        if row.get("answer") == "great":
            for aid in row.get("atom_ids") or []:
                _add_syn(str(aid), f"b2_great:{row['combo_id']}")
    for c, _arm, _prop in w2_combos:
        for aid in c.atom_ids:
            _add_syn(str(aid), f"w2_top:{c.combo_id}")
    w2_synergy = [{"atom_id": aid, "title": v[0], "macro_domain": v[1], "origin": v[2]} for aid, v in syn_atom_map.items()]
    rng.shuffle(w2_synergy)

    # Build strict private-drafts/v1 payloads & pre-commit prospective_predictions
    now_iso = datetime.now(timezone.utc).isoformat()
    p_s2 = {
        "batch_id": W2_SINGLES_ID,
        "drafts": [
            _format_single_card(f"rs2:S2-{i:02d}", r["title"], r["macro_domain"], "Blind research batch (Wave 2: Singles v2). Odds hidden.", "Singles v2 · E1+Emb")
            for i, r in enumerate(w2_singles, 1)
        ],
    }
    p_c2 = {
        "batch_id": W2_COMBOS_ID,
        "drafts": [_format_combo_card(f"rc2:C2-{i:02d}", c) for i, (c, _, _) in enumerate(w2_combos, 1)],
    }
    p_y3 = {
        "batch_id": W2_SYNERGY_ID,
        "drafts": [
            _format_single_card(f"sy3:Y3-{i:02d}", r["title"], r["macro_domain"], "Blind component check (Batch 3: Synergy). Grade standalone appeal only.", "Synergy Parts · Batch 3")
            for i, r in enumerate(w2_synergy, 1)
        ],
    }
    for p in (p_s2, p_c2, p_y3):
        validate_payload(p)

    # Save private keys & payloads strictly outside git
    s2_sha = sha256_json(p_s2)
    c2_sha = sha256_json(p_c2)
    y3_sha = sha256_json(p_y3)
    (data_dir / f"{W2_SINGLES_ID}.payload.json").write_text(json.dumps(p_s2, indent=2, ensure_ascii=False))
    (data_dir / f"{W2_COMBOS_ID}.payload.json").write_text(json.dumps(p_c2, indent=2, ensure_ascii=False))
    (data_dir / f"{W2_SYNERGY_ID}.payload.json").write_text(json.dumps(p_y3, indent=2, ensure_ascii=False))
    (data_dir / "wave2_singles_private_key.json").write_text(json.dumps({"batch_id": W2_SINGLES_ID, "manifest_sha256": s2_sha, "entries": [{"card_id": f"S2-{i:02d}", **r} for i, r in enumerate(w2_singles, 1)]}, indent=2, ensure_ascii=False))
    (data_dir / "wave2_combos_private_key.json").write_text(json.dumps({"batch_id": W2_COMBOS_ID, "manifest_sha256": c2_sha, "entries": [{"card_id": f"C2-{i:02d}", "combo_id": c.combo_id, "generator": c.generator, "arm": arm, "sampling_propensity": prop, "atom_ids": list(c.atom_ids), "titles": list(c.titles), "probabilities": list(c.probabilities), "prompt": c.prompt, "score": c.score, "w1_score": c.w1_score, "w1_predicted_grade": c.w1_predicted_grade, "feature_dict": c.feature_dict} for i, (c, arm, prop) in enumerate(w2_combos, 1)]}, indent=2, ensure_ascii=False))
    (data_dir / "wave2_synergy_private_key.json").write_text(json.dumps({"batch_id": W2_SYNERGY_ID, "manifest_sha256": y3_sha, "entries": [{"card_id": f"Y3-{i:02d}", **r} for i, r in enumerate(w2_synergy, 1)]}, indent=2, ensure_ascii=False))

    # Persist pre-grade prospective_predictions into warehouse
    pred_rows: list[tuple[Any, ...]] = []
    for i, r in enumerate(w2_singles, 1):
        pred_rows.append((sha256_text(f"{W2_SINGLES_ID}|E1_v2|{r['atom_id']}")[:24], W2_SINGLES_ID, "E1_SingleStack_v2", now_iso, s2_sha, "single_atom", r["atom_id"], r["p_playable"], r["p_great"], r["utility_score"], r["predicted_grade"], None, None, r["rank"], r["acquisition_arm"], r["sampling_propensity"], None))
    for i, (c, arm, prop) in enumerate(w2_combos, 1):
        pred_rows.append((sha256_text(f"{W2_COMBOS_ID}|E2_v1|{c.combo_id}")[:24], W2_COMBOS_ID, "E2_ComboRanker_v1", now_iso, c2_sha, "combination", c.combo_id, None, None, c.score, c.w1_predicted_grade, c.w1_score, json.dumps(c.w1_vector), i, arm, prop, c.generator))
    wconn = sqlite3.connect(str(warehouse_db))
    try:
        wconn.executemany(
            """
            INSERT OR REPLACE INTO prospective_predictions (
                prediction_id, batch_id, model_id, frozen_at, manifest_sha256,
                target_kind, target_key, p_playable, p_great, utility_score,
                predicted_grade, w1_score, w1_vector_json, rank_in_universe,
                acquisition_arm, sampling_propensity, generator
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            pred_rows,
        )
        wconn.commit()
    finally:
        wconn.close()

    # Push live to /grade (web + iOS native!)
    receipts = {}
    if push_live:
        admin_tok = (os.environ.get("ADMIN_TOKEN") or "").strip()
        if not admin_tok:
            raise RuntimeError("Missing ADMIN_TOKEN")
        for label, payload in ((W2_SINGLES_ID, p_s2), (W2_COMBOS_ID, p_c2), (W2_SYNERGY_ID, p_y3)):
            rec = _import_one(api_base, admin_tok, payload)
            receipts[label] = rec
            print(f"IMPORTED {label}: {json.dumps(rec)}", flush=True)

    summary["wave2_batches"] = {
        W2_SINGLES_ID: {"count": len(w2_singles), "arms": dict(Counter(r["acquisition_arm"] for r in w2_singles)), "manifest_sha256": s2_sha},
        W2_COMBOS_ID: {"count": len(w2_combos), "generators": dict(Counter(c.generator for c, _, _ in w2_combos)), "manifest_sha256": c2_sha},
        W2_SYNERGY_ID: {"count": len(w2_synergy), "manifest_sha256": y3_sha},
    }
    summary["import_receipts"] = receipts
    summary["spend"] = _spend_snapshot(warehouse_db)
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    out_p = data_dir / "wave2_summary.json"
    out_p.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print("WAVE 2 SPEND:", json.dumps(summary["spend"]), flush=True)
    print(f"DONE. Wrote {out_p}", flush=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--api-base", default=DEFAULT_API_BASE)
    p.add_argument("--skip-embed", action="store_true")
    p.add_argument("--skip-psychometrics", action="store_true")
    p.add_argument("--no-push", action="store_true")
    args = p.parse_args(argv)
    asyncio.run(
        run_wave2(
            args.data_dir,
            api_base=args.api_base,
            skip_embed=args.skip_embed,
            skip_psychometrics=args.skip_psychometrics,
            push_live=not args.no_push,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
