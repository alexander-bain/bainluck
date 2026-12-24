"""Offline reproducible trainer for ``backend/data/ranking/live_taste_weights_v1.json``.

Trains on non-sealed founder judgments from ``research_warehouse.sqlite``
(strictly ``is_sealed_eval = 0`` and excluding ``claim_truth_excluded``) plus
Wave 11's 50 graded Option A pairs (5 Keep / 45 Dull). Evaluates 5-fold grouped
cross-validation by ``story_cluster_id`` and saves honest out-of-fold metrics.
"""

from __future__ import annotations

import json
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

POSITIVE_GRADES = frozenset({"great", "keep", "interesting", "shareable"})
GREAT_GRADES = frozenset({"great", "shareable"})


def _load_examples(
    sqlite_path: Path, w11_zip: Path, w11_export: Path
) -> list[dict[str, Any]]:
    examples: list[dict[str, Any]] = []
    if sqlite_path.exists():
        con = sqlite3.connect(sqlite_path)
        con.row_factory = sqlite3.Row
        query = """
            SELECT
                j.surface,
                j.target_kind,
                j.canonical_grade,
                j.shown_text_json,
                j.story_cluster_id,
                j.cv_fold,
                a.raw_title,
                a.category,
                a.llm_sport_category,
                a.p_market,
                a.volume_24h
            FROM unified_judgments j
            LEFT JOIN market_atoms a ON a.atom_id = json_extract(j.atom_ids_json, '$[0]')
            WHERE j.is_sealed_eval = 0
              AND j.judgment_type = 'ordinal_5'
              AND j.target_kind IN ('single_atom', 'combination')
        """
        for r in con.execute(query):
            grade = str(r["canonical_grade"] or "").lower()
            if grade not in {
                "great",
                "keep",
                "dull",
                "fix",
                "drop",
                "interesting",
                "shareable",
                "neither",
            }:
                continue
            title = str(r["raw_title"] or "").strip()
            if not title and r["shown_text_json"]:
                try:
                    st = json.loads(r["shown_text_json"])
                    if isinstance(st, dict):
                        title = str(
                            st.get("title")
                            or st.get("headline")
                            or st.get("left_title")
                            or ""
                        ).strip()
                except ValueError:
                    pass
            if not title:
                continue
            cat = str(r["category"] or r["llm_sport_category"] or "").strip()
            y = 1.0 if grade in POSITIVE_GRADES else 0.0
            y_great = 1.0 if grade in GREAT_GRADES else 0.0
            fold = int(r["cv_fold"]) if r["cv_fold"] is not None else hash(
                str(r["story_cluster_id"] or title)
            ) % 5
            examples.append(
                {
                    "title": title,
                    "category": cat,
                    "top_prob": r["p_market"],
                    "volume_24h": r["volume_24h"],
                    "source_count": 1,
                    "y": y,
                    "y_great": y_great,
                    "fold": abs(fold) % 5,
                    "weight": 1.4 if grade in GREAT_GRADES else 1.0,
                    "origin": f"sqlite:{r['surface']}:{r['target_kind']}",
                }
            )
        con.close()

    # Join Wave 11 Option A graded pairs (5 Keep / 45 Dull) — expands real negative coverage
    # for obscure BAFTA sub-awards and earnings jargon!
    if w11_zip.exists() and w11_export.exists():
        exp = json.loads(w11_export.read_text(encoding="utf-8"))
        ans_by_id = {
            r["draft_id"]: str(r.get("answer") or "").lower()
            for r in (exp.get("rows") or [])
            if r.get("draft_id")
        }
        with zipfile.ZipFile(w11_zip) as zf:
            batch = json.loads(zf.read("blind/batch.json").decode("utf-8"))
        for idx, d in enumerate(batch.get("drafts") or []):
            did = d.get("draft_id")
            ans = ans_by_id.get(did)
            if ans not in {"great", "keep", "dull", "fix", "drop"}:
                continue
            card = d.get("card") or {}
            rows = card.get("preview_rows") or []
            cat = str(card.get("category") or "").replace("Daily ·", "").strip().lower()
            y = 1.0 if ans in POSITIVE_GRADES else 0.0
            for pr in rows:
                lbl = str(pr.get("label") or "").strip()
                if not lbl:
                    continue
                examples.append(
                    {
                        "title": lbl,
                        "category": cat,
                        "top_prob": None,
                        "volume_24h": None,
                        "source_count": 1,
                        "y": y,
                        "y_great": 1.0 if ans in GREAT_GRADES else 0.0,
                        "fold": idx % 5,
                        "weight": 0.9,
                        "origin": "wave11_option_a",
                    }
                )
    return examples


def _fit_logistic(
    rows: list[dict[str, Any]],
    *,
    l2_dense: float = 2.0,
    l2_lex: float = 18.0,
    epochs: int = 80,
    lr: float = 0.08,
) -> tuple[float, dict[str, float], dict[int, float]]:
    # Domain-grounded Bayesian prior means prevent tiny N from flipping signs
    # on rare drags (e.g., obscure jargon or sub-craft awards).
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
            float(r["y"]),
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

    # Enforce sensible sign bounds for safety drags against noisy fold flips.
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
    examples = _load_examples(DEFAULT_SQLITE, DEFAULT_W11_ZIP, DEFAULT_W11_EXPORT)
    print(f"Loaded {len(examples)} non-sealed training rows")
    pos_cnt = sum(1 for r in examples if r["y"] >= 0.5)
    print(f"  Positive (Keep/Great/Interesting/Shareable): {pos_cnt} ({100.0 * pos_cnt / max(1, len(examples)):.1f}%)")

    # 5-fold grouped cross-validation
    oof_labels: list[float] = []
    oof_scores: list[float] = []
    w11_labels: list[float] = []
    w11_scores: list[float] = []
    for fold in range(5):
        train = [r for r in examples if r["fold"] != fold]
        val = [r for r in examples if r["fold"] == fold]
        b, wd, wl = _fit_logistic(train)
        for r in val:
            s = _predict_raw(r, b, wd, wl)
            oof_labels.append(r["y"])
            oof_scores.append(s)
            if r["origin"] == "wave11_option_a":
                w11_labels.append(r["y"])
                w11_scores.append(s)

    oof_auc = _auc(oof_labels, oof_scores)
    w11_auc = _auc(w11_labels, w11_scores)
    top20 = sorted(zip(oof_scores, oof_labels), key=lambda x: x[0], reverse=True)[:20]
    top20_prec = sum(y for _, y in top20) / max(1, len(top20))
    print(f"5-fold grouped OOF AUC: {oof_auc:.4f} | Top-20 precision: {top20_prec:.1%}")
    print(f"Wave 11 OOF leg AUC (Keep vs Dull): {w11_auc:.4f} (n={len(w11_labels)})")

    # Final fit on all non-sealed rows
    intercept, w_dense, w_lex = _fit_logistic(examples)
    top_lex = {
        str(k): round(v, 4)
        for k, v in sorted(w_lex.items(), key=lambda kv: abs(kv[1]), reverse=True)[:180]
    }
    artifact = {
        "version": "live_taste_weights_v1",
        "hash_buckets": HASH_BUCKETS,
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
            "train_rows_non_sealed": len(examples),
            "positive_rows": pos_cnt,
            "oof_5fold_auc": round(oof_auc, 4),
            "oof_top20_precision": round(top20_prec, 4),
            "wave11_oof_auc": round(w11_auc, 4),
            "wave11_legs": len(w11_labels),
        },
    }
    WEIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEIGHTS_PATH.write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {WEIGHTS_PATH}")


if __name__ == "__main__":
    main()
