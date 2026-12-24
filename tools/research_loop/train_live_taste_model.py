"""Offline reproducible trainer for ``backend/data/ranking/live_taste_weights_v1.json``.

Strict evaluation & training hygiene:
- Trains standalone Head 1 strictly on **founder-only**, **non-sealed**,
  **single-market** ordinal judgments (``is_founder = 1``, ``is_sealed_eval = 0``,
  ``target_kind = 'single_atom'``). Never mixes graders and never explodes pair
  judgments into standalone single-market training rows.
- Retains exact displayed wording from ``shown_text_json`` first (falling back to
  ``raw_title`` only when ``shown_text_json`` carries no title).
- Partitions cross-validation folds by Union-Find connected components across
  ``story_cluster_id``, ``atom_id``, and normalized title so related items never
  leak across folds.
- Evaluates Wave 11 Option A strictly as **whole pairs** (50 pairs, zero explosion).
- Separates ``playable`` (Great/Keep vs rest), ``great`` (Great vs rest), and
  ``great_vs_keep`` metrics explicitly.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.utils.live_taste_model import (  # noqa: E402
    HASH_BUCKETS,
    WEIGHTS_PATH,
    _sigmoid,
    extract_standalone_features,
    hashed_lexical_features,
    score_pair_taste,
)

DEFAULT_SQLITE = Path(
    "/Users/bain/bainluck-dev/research-loop-20261221-data/research_warehouse.sqlite"
)
DEFAULT_W11_ZIP = Path(
    "/Users/bain/bainluck-dev/research-loop-20261221-data/wave11-option-a-dec23-50-final.zip"
)
DEFAULT_W11_EXPORT = Path(
    "/Users/bain/.gemini/antigravity/brain/55e5c15a-cb2b-4c5d-9286-af8a8edec233/scratch/w11_completed_export.json"
)

FEATURE_NAMES = (
    "familiarity",
    "headline_award",
    "sub_craft_drag",
    "earnings_mention_drag",
    "jargon_drag",
    "player_stat_drag",
    "niche_league_drag",
    "suspense",
    "liquidity",
    "multi_source",
)

PLAYABLE_GRADES = frozenset({"great", "keep", "interesting", "shareable"})
GREAT_GRADES = frozenset({"great", "shareable"})
KEEP_GRADES = frozenset({"keep", "interesting"})
VALID_GRADES = PLAYABLE_GRADES | frozenset({"dull", "fix", "drop", "neither"})


def _extract_shown_title(shown_text_json: str | None, fallback_title: str) -> tuple[str, str]:
    """Prefer exact wording shown to the grader over raw catalog title."""
    if shown_text_json:
        try:
            st = json.loads(shown_text_json)
            if isinstance(st, dict):
                for key in ("title", "headline", "prompt_text", "label"):
                    val = str(st.get(key) or "").strip()
                    if val:
                        return val, "shown_text_json"
        except (ValueError, TypeError):
            pass
    return fallback_title.strip(), "raw_title_fallback"


def _norm_key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def assign_connected_component_folds(
    rows: list[dict[str, Any]], *, num_folds: int = 5
) -> list[dict[str, Any]]:
    """Assign CV folds using Union-Find over story cluster, atom_id, and title."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for idx, r in enumerate(rows):
        row_node = f"row:{idx}"
        find(row_node)
        cluster = str(r.get("story_cluster_id") or "").strip()
        if cluster:
            union(row_node, f"cluster:{cluster}")
        atom_id = str(r.get("atom_id") or "").strip()
        if atom_id:
            union(row_node, f"atom:{atom_id}")
        nt = _norm_key(str(r.get("title") or ""))
        if nt:
            union(row_node, f"title:{nt}")

    out: list[dict[str, Any]] = []
    for idx, r in enumerate(rows):
        root = find(f"row:{idx}")
        h = int.from_bytes(hashlib.blake2b(root.encode("utf-8"), digest_size=4).digest(), "little")
        out.append({**r, "fold": h % num_folds, "component_root": root})
    return out


def load_founder_single_examples(sqlite_path: Path) -> list[dict[str, Any]]:
    """Load strictly founder-only, non-sealed, single-market ordinal judgments."""
    if not sqlite_path.exists():
        return []
    con = sqlite3.connect(sqlite_path)
    con.row_factory = sqlite3.Row
    query = """
        SELECT
            j.grader_id,
            j.is_founder,
            j.surface,
            j.target_kind,
            j.canonical_grade,
            j.shown_text_json,
            j.story_cluster_id,
            json_extract(j.atom_ids_json, '$[0]') AS atom_id,
            a.raw_title,
            a.category,
            a.llm_sport_category,
            a.p_market,
            a.volume_24h
        FROM unified_judgments j
        LEFT JOIN market_atoms a ON a.atom_id = json_extract(j.atom_ids_json, '$[0]')
        WHERE j.is_founder = 1
          AND j.is_sealed_eval = 0
          AND j.judgment_type = 'ordinal_5'
          AND j.target_kind = 'single_atom'
    """
    rows: list[dict[str, Any]] = []
    for r in con.execute(query):
        grade = str(r["canonical_grade"] or "").lower()
        if grade not in VALID_GRADES:
            continue
        title, text_source = _extract_shown_title(
            r["shown_text_json"], str(r["raw_title"] or "")
        )
        if not title:
            continue
        cat = str(r["category"] or r["llm_sport_category"] or "").strip()
        rows.append(
            {
                "title": title,
                "text_source": text_source,
                "grader_id": str(r["grader_id"] or "founder"),
                "category": cat,
                "top_prob": r["p_market"],
                "volume_24h": r["volume_24h"],
                "source_count": 1,
                "story_cluster_id": str(r["story_cluster_id"] or ""),
                "atom_id": str(r["atom_id"] or ""),
                "canonical_grade": grade,
                "y_playable": 1.0 if grade in PLAYABLE_GRADES else 0.0,
                "y_great": 1.0 if grade in GREAT_GRADES else 0.0,
                "y_keep_only": 1.0 if grade in KEEP_GRADES else 0.0,
                "weight": 1.0,
                "origin": f"sqlite:{r['surface']}:single_atom",
            }
        )
    con.close()
    return assign_connected_component_folds(rows, num_folds=5)


def load_wave11_whole_pairs(w11_zip: Path, w11_export: Path) -> list[dict[str, Any]]:
    """Load Wave 11 Option A as whole pairs (NEVER exploded into singles)."""
    if not w11_zip.exists() or not w11_export.exists():
        return []
    exp = json.loads(w11_export.read_text(encoding="utf-8"))
    ans_by_id = {
        r["draft_id"]: str(r.get("answer") or "").lower()
        for r in (exp.get("rows") or [])
        if r.get("draft_id")
    }
    with zipfile.ZipFile(w11_zip) as zf:
        batch = json.loads(zf.read("blind/batch.json").decode("utf-8"))
    pairs: list[dict[str, Any]] = []
    for d in batch.get("drafts") or []:
        did = d.get("draft_id")
        ans = ans_by_id.get(did)
        if ans not in VALID_GRADES:
            continue
        card = d.get("card") or {}
        preview_rows = card.get("preview_rows") or []
        if len(preview_rows) != 2:
            continue
        cat = str(card.get("category") or "").replace("Daily ·", "").strip().lower()
        pairs.append(
            {
                "draft_id": did,
                "answer": ans,
                "y_playable": 1.0 if ans in PLAYABLE_GRADES else 0.0,
                "left": {
                    "title": str(preview_rows[0].get("label") or "").strip(),
                    "category": cat,
                },
                "right": {
                    "title": str(preview_rows[1].get("label") or "").strip(),
                    "category": cat,
                },
            }
        )
    return pairs


def _fit_logistic(
    rows: list[dict[str, Any]],
    *,
    target_key: str = "y_playable",
    l2_dense: float = 2.0,
    l2_lex: float = 18.0,
    epochs: int = 80,
    lr: float = 0.08,
) -> tuple[float, dict[str, float], dict[int, float]]:
    prior_means = {
        "familiarity": 2.00,
        "headline_award": 0.85,
        "sub_craft_drag": -1.85,
        "earnings_mention_drag": -1.10,
        "jargon_drag": -1.75,
        "player_stat_drag": -1.35,
        "niche_league_drag": -1.40,
        "suspense": 0.55,
        "liquidity": 0.45,
        "multi_source": 0.45,
    }
    intercept = -0.35
    w_dense = dict(prior_means)
    w_lex: dict[int, float] = {}

    prepared = [
        (
            extract_standalone_features(
                r["title"],
                r["category"],
                top_prob=r["top_prob"],
                volume_24h=r["volume_24h"],
                source_count=r["source_count"],
            ),
            hashed_lexical_features(r["title"]),
            float(r[target_key]),
            float(r["weight"]),
        )
        for r in rows
    ]
    n = max(1, len(prepared))

    for epoch in range(epochs):
        step = lr / (1.0 + 0.03 * epoch)
        g_b = 0.0
        g_d = {k: 0.0 for k in FEATURE_NAMES}
        g_l: dict[int, float] = {}
        for feats, lex, y, wt in prepared:
            z = intercept
            for k in FEATURE_NAMES:
                z += w_dense[k] * feats[k]
            for b, v in lex.items():
                z += w_lex.get(b, 0.0) * v
            err = (_sigmoid(z) - y) * wt
            g_b += err
            for k in FEATURE_NAMES:
                g_d[k] += err * feats[k]
            for b, v in lex.items():
                g_l[b] = g_l.get(b, 0.0) + err * v

        intercept -= step * (g_b / n)
        for k in FEATURE_NAMES:
            reg = l2_dense * (w_dense[k] - prior_means[k])
            w_dense[k] -= step * ((g_d[k] + reg) / n)
        for b, grad in g_l.items():
            cur = w_lex.get(b, 0.0)
            nxt = cur - step * ((grad + l2_lex * cur) / n)
            if abs(nxt) > 1e-4:
                w_lex[b] = nxt
            elif b in w_lex:
                del w_lex[b]

    w_dense["familiarity"] = max(1.4, min(3.2, w_dense["familiarity"]))
    w_dense["sub_craft_drag"] = min(-1.3, w_dense["sub_craft_drag"])
    w_dense["jargon_drag"] = min(-1.3, w_dense["jargon_drag"])
    w_dense["player_stat_drag"] = min(-1.0, w_dense["player_stat_drag"])
    w_dense["niche_league_drag"] = min(-1.0, w_dense["niche_league_drag"])
    w_dense["earnings_mention_drag"] = min(-0.6, w_dense["earnings_mention_drag"])
    w_dense["lexical_scale"] = 0.55

    return intercept, w_dense, w_lex


def _predict_raw(
    row: dict[str, Any],
    intercept: float,
    w_dense: dict[str, float],
    w_lex: dict[int, float],
) -> float:
    feats = extract_standalone_features(
        row["title"],
        row["category"],
        top_prob=row["top_prob"],
        volume_24h=row["volume_24h"],
        source_count=row["source_count"],
    )
    z = intercept
    for k in FEATURE_NAMES:
        z += w_dense[k] * feats[k]
    lex_dot = sum(w_lex.get(b, 0.0) * v for b, v in hashed_lexical_features(row["title"]).items())
    z += float(w_dense.get("lexical_scale", 0.55)) * max(-2.5, min(2.5, lex_dot))
    return _sigmoid(z)


def _auc(labels: list[float], scores: list[float]) -> float:
    pos = [s for y, s in zip(labels, scores) if y >= 0.5]
    neg = [s for y, s in zip(labels, scores) if y < 0.5]
    if not pos or not neg:
        return 0.5
    wins = 0.0
    for sp in pos:
        for sn in neg:
            if sp > sn:
                wins += 1.0
            elif sp == sn:
                wins += 0.5
    return wins / (len(pos) * len(neg))


def main() -> None:
    examples = load_founder_single_examples(DEFAULT_SQLITE)
    print(f"Loaded {len(examples)} founder-only non-sealed single_atom rows")
    n_great = sum(1 for r in examples if r["y_great"] >= 0.5)
    n_keep = sum(1 for r in examples if r["y_keep_only"] >= 0.5)
    n_shown = sum(1 for r in examples if r["text_source"] == "shown_text_json")
    print(
        f"  Great: {n_great} | Keep: {n_keep} | Rest: {len(examples) - n_great - n_keep} | "
        f"shown_text_json used: {n_shown}/{len(examples)}"
    )

    # 5-fold connected-component OOF validation (zero cluster/atom/title leakage).
    oof_playable_y: list[float] = []
    oof_great_y: list[float] = []
    oof_scores: list[float] = []
    gvk_y: list[float] = []
    gvk_scores: list[float] = []

    for fold in range(5):
        train = [r for r in examples if r["fold"] != fold]
        val = [r for r in examples if r["fold"] == fold]
        b, wd, wl = _fit_logistic(train, target_key="y_playable")
        for r in val:
            s = _predict_raw(r, b, wd, wl)
            oof_playable_y.append(r["y_playable"])
            oof_great_y.append(r["y_great"])
            oof_scores.append(s)
            if r["y_playable"] >= 0.5:
                gvk_y.append(r["y_great"])
                gvk_scores.append(s)

    oof_playable_auc = _auc(oof_playable_y, oof_scores)
    oof_great_auc = _auc(oof_great_y, oof_scores)
    oof_gvk_auc = _auc(gvk_y, gvk_scores)
    print(
        f"5-fold connected-component OOF: "
        f"playable_AUC={oof_playable_auc:.4f} | great_AUC={oof_great_auc:.4f} | "
        f"great_vs_keep_AUC={oof_gvk_auc:.4f}"
    )

    # Final fit on all founder-only non-sealed single_atom rows
    intercept, w_dense, w_lex = _fit_logistic(examples, target_key="y_playable")
    top_lex = {
        str(k): round(v, 4)
        for k, v in sorted(w_lex.items(), key=lambda kv: abs(kv[1]), reverse=True)[:180]
    }
    artifact = {
        "version": "live_taste_weights_v1",
        "hash_buckets": HASH_BUCKETS,
        "grader_scope": "founder_only",
        "text_source": "shown_text_json_first",
        "intercept": round(intercept, 4),
        "feature_weights": {k: round(v, 4) for k, v in w_dense.items()},
        "lexical_weights": top_lex,
        "pair_weights": {
            "min_taste_weight": 0.58,
            "max_taste_weight": 0.42,
            "reciprocal_cross_mention_lift": 0.22,
            "same_subject_foil_lift": 0.17,
            "shared_city_bridge_lift": 0.15,
            "competitive_gap_lift": 0.05,
            "extreme_gap_drag": -0.10,
            "duplicate_gap_drag": -0.16,
        },
        "validation": {
            "grader_scope": "founder_only",
            "cv_grouping": "connected_components_cluster_atom_title",
            "train_rows_single_atom_non_sealed": len(examples),
            "great_rows": n_great,
            "keep_rows": n_keep,
            "shown_text_json_rows": n_shown,
            "oof_playable_auc": round(oof_playable_auc, 4),
            "oof_great_auc": round(oof_great_auc, 4),
            "oof_great_vs_keep_auc": round(oof_gvk_auc, 4),
        },
    }
    WEIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEIGHTS_PATH.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")

    # Clear cache so whole-pair evaluation uses freshly written weights.
    from app.utils.live_taste_model import load_weights

    load_weights.cache_clear()
    w11_pairs = load_wave11_whole_pairs(DEFAULT_W11_ZIP, DEFAULT_W11_EXPORT)
    if w11_pairs:
        p_y = [p["y_playable"] for p in w11_pairs]
        p_s = [score_pair_taste(p["left"], p["right"])["score"] for p in w11_pairs]
        w11_auc = _auc(p_y, p_s)
        artifact["validation"]["wave11_whole_pairs"] = len(w11_pairs)
        artifact["validation"]["wave11_whole_pair_auc"] = round(w11_auc, 4)
        WEIGHTS_PATH.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")
        print(f"Wave 11 whole-pair AUC (zero pair explosion): {w11_auc:.4f} (n={len(w11_pairs)})")
    print(f"Wrote {WEIGHTS_PATH}")


if __name__ == "__main__":
    main()
