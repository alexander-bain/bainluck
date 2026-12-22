"""Evaluation harness: leak-free 5-fold cluster CV, exact tests, and LOSCO benchmark.

Public entry points:
  - ``run_single_cv_benchmark(warehouse_db_path, *, include_sealed=False)``
  - ``run_losco_89_great_benchmark(warehouse_db_path, *, max_haystack=20000)``
  - ``exact_discordant_permutation_test(a_top20, b_top20, great_keys)``
  - ``hajek_ipw_estimate(values, propensities, clip_max=25.0)``
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .single_engine import (
    B0_Random,
    B1_Discover_Incumbent,
    B2_FunRank_Hashed,
    BaseRanker,
    E1_SingleStack,
    MarketItem,
    PairwisePair,
    ScoreOutput,
    fetch_catalog_atoms,
    load_training_dataset,
    select_diverse_topk,
)


# ---------------------------------------------------------------------------
# Statistical primitives
# ---------------------------------------------------------------------------


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def exact_discordant_permutation_test(
    a_top20: set[str],
    b_top20: set[str],
    great_keys: set[str],
) -> dict[str, Any]:
    """Exact one-sided hypergeometric tail test over discordant top-20 slots.

    Tests ``H0`` that the ``Great`` items appearing in ``(A \\ B) U (B \\ A)`` are
    distributed uniformly at random across the differing slots between A and B.
    """
    only_a = set(a_top20) - set(b_top20)
    only_b = set(b_top20) - set(a_top20)
    n_a = len(only_a)
    n_b = len(only_b)
    n_total = n_a + n_b
    k_a = len(only_a & great_keys)
    k_b = len(only_b & great_keys)
    k_total = k_a + k_b
    shared = len(set(a_top20) & set(b_top20))
    shared_great = len(set(a_top20) & set(b_top20) & great_keys)

    if n_total == 0 or k_total == 0 or k_total == n_total:
        return {
            "a_great": len(set(a_top20) & great_keys),
            "b_great": len(set(b_top20) & great_keys),
            "delta_great": k_a - k_b,
            "shared_slots": shared,
            "shared_great": shared_great,
            "discordant_a": n_a,
            "discordant_b": n_b,
            "discordant_great_a": k_a,
            "discordant_great_b": k_b,
            "p_value_one_sided": 1.0,
            "p_value_lower_tail": 1.0,
            "p_value_two_sided": 1.0,
        }

    denom = math.comb(n_total, n_a)
    lo = max(0, k_total - n_b)
    hi = min(k_total, n_a)
    pmfs: dict[int, float] = {}
    for x in range(lo, hi + 1):
        pmfs[x] = (math.comb(k_total, x) * math.comb(n_total - k_total, n_a - x)) / denom
    p_obs = pmfs.get(k_a, 0.0)
    p_upper = min(1.0, sum(v for x, v in pmfs.items() if x >= k_a))
    p_lower = min(1.0, sum(v for x, v in pmfs.items() if x <= k_a))
    p_two = min(1.0, sum(v for v in pmfs.values() if v <= p_obs + 1e-12))

    return {
        "a_great": len(set(a_top20) & great_keys),
        "b_great": len(set(b_top20) & great_keys),
        "delta_great": k_a - k_b,
        "shared_slots": shared,
        "shared_great": shared_great,
        "discordant_a": n_a,
        "discordant_b": n_b,
        "discordant_great_a": k_a,
        "discordant_great_b": k_b,
        "p_value_one_sided": float(p_upper),
        "p_value_lower_tail": float(p_lower),
        "p_value_two_sided": float(p_two),
    }


def hajek_ipw_estimate(
    values: Sequence[float],
    propensities: Sequence[float],
    clip_max: float = 25.0,
) -> float:
    """Self-normalized Hájek inverse-probability weighted mean with clipping."""
    if len(values) != len(propensities):
        raise ValueError("values and propensities must have equal length")
    if not values:
        return 0.0
    num = 0.0
    den = 0.0
    for v, p in zip(values, propensities):
        pc = max(1e-12, float(p))
        w = min(1.0 / pc, float(clip_max))
        num += w * float(v)
        den += w
    return float(num / den) if den > 0.0 else 0.0


def _roc_auc(y_true: Sequence[int], scores: Sequence[float]) -> float | None:
    """Exact tie-aware ROC-AUC using average-rank Mann-Whitney U statistic."""
    n = len(y_true)
    n_pos = sum(y_true)
    n_neg = n - n_pos
    if n_pos == 0 or n_neg == 0:
        return None
    pairs = sorted(zip(scores, y_true), key=lambda kv: kv[0])
    rank_sum_pos = 0.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0  # 1-indexed average rank
        for k in range(i, j + 1):
            if pairs[k][1] == 1:
                rank_sum_pos += avg_rank
        i = j + 1
    u = rank_sum_pos - n_pos * (n_pos + 1) / 2.0
    return float(u / (n_pos * n_neg))


def _average_precision(y_true: Sequence[int], scores: Sequence[float]) -> float | None:
    """Exact Average Precision (area under step PR curve)."""
    n_pos = sum(y_true)
    if n_pos == 0:
        return None
    order = sorted(range(len(y_true)), key=lambda i: (-scores[i], i))
    tp = 0
    ap_sum = 0.0
    for rank, idx in enumerate(order, start=1):
        if y_true[idx] == 1:
            tp += 1
            ap_sum += tp / float(rank)
    return float(ap_sum / n_pos)


def _brier_score(y_true: Sequence[int], probs: Sequence[float]) -> float | None:
    if not y_true:
        return None
    return float(sum((float(p) - float(y)) ** 2 for y, p in zip(y_true, probs)) / len(y_true))


def _ece_10bin(y_true: Sequence[int], probs: Sequence[float], n_bins: int = 10) -> float | None:
    n = len(y_true)
    if n == 0:
        return None
    bins: list[list[tuple[int, float]]] = [[] for _ in range(n_bins)]
    for y, p in zip(y_true, probs):
        pc = max(0.0, min(1.0, float(p)))
        idx = min(n_bins - 1, int(pc * n_bins))
        bins[idx].append((int(y), pc))
    ece = 0.0
    for b in bins:
        if not b:
            continue
        acc = sum(y for y, _ in b) / len(b)
        conf = sum(p for _, p in b) / len(b)
        ece += (len(b) / n) * abs(acc - conf)
    return float(ece)


def _mean_ignore_none(vals: Sequence[float | None]) -> float | None:
    clean = [float(v) for v in vals if v is not None]
    return float(sum(clean) / len(clean)) if clean else None


def _median(vals: Sequence[float]) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    m = len(s) // 2
    if len(s) % 2 == 1:
        return float(s[m])
    return float(0.5 * (s[m - 1] + s[m]))


def _save_run_metadata(conn: sqlite3.Connection, key: str, payload: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO run_metadata(key, value_json, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
                                       updated_at = excluded.updated_at
        """,
        (key, json.dumps(payload, sort_keys=True, ensure_ascii=False), _utc_now_iso()),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Leak-free 5-fold story_cluster_id + normalized_title grouping
# ---------------------------------------------------------------------------


def _build_leak_free_folds(
    items: Sequence[MarketItem],
    n_folds: int = 5,
) -> tuple[list[int], dict[str, Any]]:
    """Assign each item to a fold ``0..n_folds-1`` with zero cluster or title leakage.

    If pre-existing ``cv_fold`` values already respect ``story_cluster_id`` and
    normalized-title disjointness across all folds, preserves them verbatim.
    Otherwise merges connected components sharing either ``story_cluster_id`` or
    normalized title and assigns balanced folds deterministically.
    """
    n = len(items)
    if n == 0:
        return [], {"strategy": "empty", "n_folds": 0}

    # Check if existing cv_fold assignments are valid and leak-free
    all_have_fold = all(it.cv_fold is not None and 0 <= it.cv_fold < n_folds for it in items)
    if all_have_fold:
        folds = [int(it.cv_fold) for it in items if it.cv_fold is not None]
        if len(set(folds)) == n_folds and _check_zero_leakage(items, folds, n_folds, raise_err=False):
            return folds, {"strategy": "existing_verified", "n_folds": n_folds}

    # Union-Find over story_cluster_id and normalized title
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    first_cluster: dict[str, int] = {}
    first_title: dict[str, int] = {}
    for idx, it in enumerate(items):
        cid = it.story_cluster_id or it.atom_id
        if cid in first_cluster:
            union(idx, first_cluster[cid])
        else:
            first_cluster[cid] = idx
        nt = it.normalized_title()
        if nt:
            if nt in first_title:
                union(idx, first_title[nt])
            else:
                first_title[nt] = idx

    groups: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        groups[find(idx)].append(idx)

    actual_k = min(n_folds, len(groups))
    # Sort largest great count first, then largest size, then deterministic hash
    sorted_groups = sorted(
        groups.values(),
        key=lambda idxs: (
            -sum(1 for i in idxs if (items[i].canonical_grade or "").lower() == "great"),
            -len(idxs),
            _sha256_hex(items[idxs[0]].story_cluster_id or items[idxs[0]].atom_id),
        ),
    )
    fold_greats = [0] * actual_k
    fold_sizes = [0] * actual_k
    folds = [0] * n
    for idxs in sorted_groups:
        target = min(range(actual_k), key=lambda f: (fold_greats[f], fold_sizes[f], f))
        g_cnt = sum(1 for i in idxs if (items[i].canonical_grade or "").lower() == "great")
        for i in idxs:
            folds[i] = target
        fold_greats[target] += g_cnt
        fold_sizes[target] += len(idxs)

    _check_zero_leakage(items, folds, actual_k, raise_err=True)
    return folds, {
        "strategy": "union_find_balanced",
        "n_folds": actual_k,
        "fold_sizes": fold_sizes,
        "fold_great_counts": fold_greats,
        "unique_components": len(groups),
    }


def _check_zero_leakage(
    items: Sequence[MarketItem],
    folds: Sequence[int],
    n_folds: int,
    *,
    raise_err: bool = True,
) -> bool:
    for f in range(n_folds):
        tr_clusters = {items[i].story_cluster_id for i in range(len(items)) if folds[i] != f and items[i].story_cluster_id}
        va_clusters = {items[i].story_cluster_id for i in range(len(items)) if folds[i] == f and items[i].story_cluster_id}
        cluster_overlap = tr_clusters & va_clusters

        tr_titles = {items[i].normalized_title() for i in range(len(items)) if folds[i] != f and items[i].normalized_title()}
        va_titles = {items[i].normalized_title() for i in range(len(items)) if folds[i] == f and items[i].normalized_title()}
        title_overlap = tr_titles & va_titles

        if cluster_overlap or title_overlap:
            if raise_err:
                raise AssertionError(
                    f"CV leakage detected in fold {f}: "
                    f"shared_clusters={len(cluster_overlap)}, shared_titles={len(title_overlap)}"
                )
            return False
    return True


def _filter_non_leaking_pairs(
    pairs: Sequence[PairwisePair],
    val_items: Sequence[MarketItem],
) -> list[PairwisePair]:
    """Exclude any pairwise pair overlapping val fold clusters or normalized titles."""
    val_clusters = {it.story_cluster_id for it in val_items if it.story_cluster_id}
    val_titles = {it.normalized_title() for it in val_items if it.normalized_title()}
    val_atoms = {it.atom_id for it in val_items}
    out: list[PairwisePair] = []
    for pair in pairs:
        if pair.winner.atom_id in val_atoms or pair.loser.atom_id in val_atoms:
            continue
        if (pair.winner.story_cluster_id in val_clusters) or (pair.loser.story_cluster_id in val_clusters):
            continue
        if (pair.winner.normalized_title() in val_titles) or (pair.loser.normalized_title() in val_titles):
            continue
        out.append(pair)
    return out


# ---------------------------------------------------------------------------
# Metric computation
# ---------------------------------------------------------------------------


def _compute_slice_metrics(
    items: Sequence[MarketItem],
    scores: Sequence[ScoreOutput],
    *,
    k: int = 20,
) -> dict[str, Any]:
    if not items:
        return {}
    by_idx = list(zip(items, scores))
    ranked = sorted(by_idx, key=lambda pair: (-pair[1].utility_score, _sha256_hex(pair[1].item_key)))
    top_k = ranked[: min(k, len(ranked))]
    diverse_outputs = select_diverse_topk(scores, k=k)
    item_by_key = {sc.item_key: it for it, sc in by_idx}
    top_k_div = [(item_by_key[sc.item_key], sc) for sc in diverse_outputs if sc.item_key in item_by_key]

    y_great = [1 if (it.canonical_grade or "").lower() == "great" else 0 for it, _ in by_idx]
    y_prob = [sc.p_great for _, sc in by_idx]
    y_util = [sc.utility_score for _, sc in by_idx]

    gk_pairs = [
        (1 if (it.canonical_grade or "").lower() == "great" else 0, sc.utility_score)
        for it, sc in by_idx
        if (it.canonical_grade or "").lower() in {"great", "keep"}
    ]
    gk_y = [p[0] for p in gk_pairs]
    gk_s = [p[1] for p in gk_pairs]

    def _grade_counts(slice_rows: Sequence[tuple[MarketItem, ScoreOutput]]) -> dict[str, Any]:
        n_s = len(slice_rows)
        if n_s == 0:
            return {"great": 0, "great_or_keep": 0, "dull": 0, "unique_subjects": 0, "diversity_ratio": 0.0}
        g = sum(1 for it, _ in slice_rows if (it.canonical_grade or "").lower() == "great")
        gk = sum(1 for it, _ in slice_rows if (it.canonical_grade or "").lower() in {"great", "keep"})
        dull = sum(1 for it, _ in slice_rows if (it.canonical_grade or "").lower() == "dull")
        subjects = {it.effective_subject_id() for it, _ in slice_rows}
        return {
            "great": g,
            "great_or_keep": gk,
            "dull": dull,
            "unique_subjects": len(subjects),
            "diversity_ratio": float(len(subjects) / n_s),
        }

    raw_tk = _grade_counts(top_k)
    div_tk = _grade_counts(top_k_div)
    return {
        "n": len(items),
        "n_great": sum(y_great),
        "great_at_20": raw_tk["great"],
        "great_or_keep_at_20": raw_tk["great_or_keep"],
        "dull_at_20": raw_tk["dull"],
        "subject_diversity_at_20": raw_tk["diversity_ratio"],
        "unique_subjects_at_20": raw_tk["unique_subjects"],
        "diverse_great_at_20": div_tk["great"],
        "diverse_great_or_keep_at_20": div_tk["great_or_keep"],
        "diverse_dull_at_20": div_tk["dull"],
        "diverse_subject_diversity_at_20": div_tk["diversity_ratio"],
        "roc_auc_great_vs_all": _roc_auc(y_great, y_util),
        "roc_auc_great_vs_keep": _roc_auc(gk_y, gk_s),
        "average_precision_great": _average_precision(y_great, y_util),
        "ece": _ece_10bin(y_great, y_prob, n_bins=10),
        "brier_great": _brier_score(y_great, y_prob),
    }


def _model_factories() -> list[tuple[str, Callable[[], BaseRanker]]]:
    return [
        ("B0_Random", lambda: B0_Random()),
        ("B1_Discover_Incumbent", lambda: B1_Discover_Incumbent()),
        ("B2_FunRank_Hashed", lambda: B2_FunRank_Hashed()),
        (
            "E1_SingleBinary_Ablation",
            lambda: E1_SingleStack(mode="single_binary", use_pairwise=False, use_cached_traits=False),
        ),
        (
            "E1_SingleStack",
            lambda: E1_SingleStack(mode="two_head_bt", use_pairwise=True, use_cached_traits=False),
        ),
    ]


# ---------------------------------------------------------------------------
# Public Benchmark 1: 5-Fold story_cluster_id CV
# ---------------------------------------------------------------------------


def run_single_cv_benchmark(
    warehouse_db_path: Path,
    *,
    include_sealed: bool = False,
    save_to_db: bool = True,
) -> dict[str, Any]:
    """Run leak-free 5-fold ``story_cluster_id`` CV comparing all ranking models."""
    db_path = Path(warehouse_db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        ds = load_training_dataset(conn, include_sealed=include_sealed)
        items: list[MarketItem] = ds["items"]
        pairs: list[PairwisePair] = ds["pairs"]

        # Historical Great old_1450_eligible drop rate
        great_items = [it for it in items if (it.canonical_grade or "").lower() == "great"]
        n_great_total = len(great_items)
        n_great_old_eligible = sum(1 for it in great_items if it.old_1450_eligible == 1)
        old_1450_drop_rate = (
            float((n_great_total - n_great_old_eligible) / n_great_total)
            if n_great_total > 0
            else None
        )

        if len(items) < 5:
            result = {
                "status": "insufficient_data",
                "dataset_stats": ds["stats"],
                "old_1450_audit": {
                    "n_historical_greats": n_great_total,
                    "n_old_1450_eligible": n_great_old_eligible,
                    "drop_rate": old_1450_drop_rate,
                },
                "models": {},
                "comparisons": {},
            }
            if save_to_db:
                _save_run_metadata(conn, "single_cv_benchmark", result)
            return result

        folds, fold_meta = _build_leak_free_folds(items, n_folds=5)
        n_folds = fold_meta["n_folds"]
        # Strict assertion: zero cluster & zero normalized-title leakage
        _check_zero_leakage(items, folds, n_folds, raise_err=True)

        factories = _model_factories()
        oof_scores_by_model: dict[str, dict[int, ScoreOutput]] = {name: {} for name, _ in factories}
        fold_metrics_by_model: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in factories}
        fold_pair_counts: list[int] = []

        for f in range(n_folds):
            tr_idxs = [i for i in range(len(items)) if folds[i] != f]
            va_idxs = [i for i in range(len(items)) if folds[i] == f]
            tr_items = [items[i] for i in tr_idxs]
            va_items = [items[i] for i in va_idxs]
            tr_pairs = _filter_non_leaking_pairs(pairs, va_items)
            fold_pair_counts.append(len(tr_pairs))

            for name, factory in factories:
                model = factory()
                model.fit(tr_items, tr_pairs)
                preds = model.predict(va_items)
                for idx, sc in zip(va_idxs, preds):
                    oof_scores_by_model[name][idx] = sc
                fm = _compute_slice_metrics(va_items, preds, k=20)
                fm["fold"] = f
                fold_metrics_by_model[name].append(fm)

        # Aggregate pooled OOF + mean-per-fold metrics
        model_reports: dict[str, Any] = {}
        pooled_top20_keys: dict[str, set[str]] = {}
        pooled_top20_div_keys: dict[str, set[str]] = {}
        great_keys = {it.effective_key() for it in items if (it.canonical_grade or "").lower() == "great"}

        metric_keys = (
            "great_at_20",
            "great_or_keep_at_20",
            "dull_at_20",
            "subject_diversity_at_20",
            "diverse_great_at_20",
            "diverse_great_or_keep_at_20",
            "diverse_dull_at_20",
            "diverse_subject_diversity_at_20",
            "roc_auc_great_vs_all",
            "roc_auc_great_vs_keep",
            "average_precision_great",
            "ece",
            "brier_great",
        )

        for name, _ in factories:
            ordered_preds = [oof_scores_by_model[name][i] for i in range(len(items))]
            pooled = _compute_slice_metrics(items, ordered_preds, k=20)
            fms = fold_metrics_by_model[name]
            mean_per_fold = {mk: _mean_ignore_none([fm.get(mk) for fm in fms]) for mk in metric_keys}
            model_reports[name] = {
                "pooled_oof": pooled,
                "mean_per_fold": mean_per_fold,
                "per_fold": fms,
            }
            ranked_keys = [
                sc.item_key
                for sc in sorted(ordered_preds, key=lambda x: (-x.utility_score, _sha256_hex(x.item_key)))[:20]
            ]
            pooled_top20_keys[name] = set(ranked_keys)
            pooled_top20_div_keys[name] = {sc.item_key for sc in select_diverse_topk(ordered_preds, k=20)}

        def _paired_summary(a_name: str, b_name: str) -> dict[str, Any]:
            a_fms = fold_metrics_by_model[a_name]
            b_fms = fold_metrics_by_model[b_name]
            wins = sum(1 for a, b in zip(a_fms, b_fms) if (a.get("roc_auc_great_vs_keep") or 0.0) > (b.get("roc_auc_great_vs_keep") or 0.0))
            losses = sum(1 for a, b in zip(a_fms, b_fms) if (a.get("roc_auc_great_vs_keep") or 0.0) < (b.get("roc_auc_great_vs_keep") or 0.0))
            ties = len(a_fms) - wins - losses
            auc_a = model_reports[a_name]["pooled_oof"]["roc_auc_great_vs_keep"]
            auc_b = model_reports[b_name]["pooled_oof"]["roc_auc_great_vs_keep"]
            return {
                "exact_test_top20_raw": exact_discordant_permutation_test(
                    pooled_top20_keys[a_name], pooled_top20_keys[b_name], great_keys
                ),
                "exact_test_top20_diverse": exact_discordant_permutation_test(
                    pooled_top20_div_keys[a_name], pooled_top20_div_keys[b_name], great_keys
                ),
                "delta_pooled_roc_auc_great_vs_keep": (
                    float(auc_a - auc_b) if (auc_a is not None and auc_b is not None) else None
                ),
                "fold_wtl_auc_great_vs_keep": {"wins": wins, "ties": ties, "losses": losses},
            }

        comparisons = {
            "E1_SingleStack_vs_B2_FunRank_Hashed": _paired_summary("E1_SingleStack", "B2_FunRank_Hashed"),
            "E1_SingleStack_vs_B1_Discover_Incumbent": _paired_summary("E1_SingleStack", "B1_Discover_Incumbent"),
            "E1_SingleStack_vs_E1_SingleBinary_Ablation": _paired_summary("E1_SingleStack", "E1_SingleBinary_Ablation"),
        }

        result = {
            "status": "ok",
            "created_at": _utc_now_iso(),
            "include_sealed": include_sealed,
            "dataset_stats": ds["stats"],
            "folds": {**fold_meta, "train_pair_counts_per_fold": fold_pair_counts},
            "old_1450_audit": {
                "n_historical_greats": n_great_total,
                "n_old_1450_eligible": n_great_old_eligible,
                "n_dropped_by_old_1450": n_great_total - n_great_old_eligible,
                "drop_rate": old_1450_drop_rate,
            },
            "models": model_reports,
            "comparisons": comparisons,
        }
        if save_to_db:
            _save_run_metadata(conn, "single_cv_benchmark", result)
        return result
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Public Benchmark 2: LOSCO 89-Great Needle-in-a-Haystack
# ---------------------------------------------------------------------------


def _dedup_entailment_groups(items: Sequence[MarketItem]) -> list[MarketItem]:
    """Keep 1 representative per ``entailment_group_id`` (non-ladder haystack)."""
    best: dict[str, MarketItem] = {}
    for it in items:
        eg = it.entailment_group_id or it.atom_id
        prev = best.get(eg)
        key_it = (float(it.discover_incumbent_score or 0.0), float(it.volume_24h or 0.0), _sha256_hex(it.atom_id))
        if prev is None:
            best[eg] = it
        else:
            key_prev = (float(prev.discover_incumbent_score or 0.0), float(prev.volume_24h or 0.0), _sha256_hex(prev.atom_id))
            if key_it > key_prev:
                best[eg] = it
    return list(best.values())


def _summarize_haystack_ranks(
    needle_ranks: Sequence[int],
    haystack_sizes: Sequence[int],
) -> dict[str, Any]:
    if not needle_ranks:
        return {
            "n_needles": 0,
            "median_rank": None,
            "median_percentile_rank": None,
            "recall_at_100": None,
            "recall_at_500": None,
            "recall_at_1000": None,
            "enrichment_at_100": None,
            "enrichment_at_500": None,
            "enrichment_at_1000": None,
        }
    pcts = [float(r) / float(max(1, sz)) for r, sz in zip(needle_ranks, haystack_sizes)]
    mean_sz = sum(haystack_sizes) / len(haystack_sizes)
    r100 = sum(1 for r in needle_ranks if r <= 100) / len(needle_ranks)
    r500 = sum(1 for r in needle_ranks if r <= 500) / len(needle_ranks)
    r1000 = sum(1 for r in needle_ranks if r <= 1000) / len(needle_ranks)
    return {
        "n_needles": len(needle_ranks),
        "mean_haystack_size": float(mean_sz),
        "median_rank": _median([float(r) for r in needle_ranks]),
        "median_percentile_rank": _median(pcts),  # 0.0 = #1 (best), 1.0 = bottom
        "recall_at_100": float(r100),
        "recall_at_500": float(r500),
        "recall_at_1000": float(r1000),
        "enrichment_at_100": float(r100 / min(1.0, 100.0 / max(1.0, mean_sz))),
        "enrichment_at_500": float(r500 / min(1.0, 500.0 / max(1.0, mean_sz))),
        "enrichment_at_1000": float(r1000 / min(1.0, 1000.0 / max(1.0, mean_sz))),
    }


def run_losco_89_great_benchmark(
    warehouse_db_path: Path,
    *,
    max_haystack: int = 20000,
    save_to_db: bool = True,
) -> dict[str, Any]:
    """LOSCO 89-Great Needle-in-a-Haystack benchmark across 5 cluster folds.

    For each fold, trains ``B2_FunRank_Hashed`` and ``E1_SingleStack`` on the
    4 training folds of judged records, then scores held-out ``Great`` needles
    embedded inside ungraded valid non-ladder catalog candidates (excluding
    training clusters, capped at ``max_haystack``).
    """
    db_path = Path(warehouse_db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        ds = load_training_dataset(conn, include_sealed=False)
        items: list[MarketItem] = ds["items"]
        pairs: list[PairwisePair] = ds["pairs"]
        if len(items) < 5:
            result = {"status": "insufficient_data", "dataset_stats": ds["stats"], "models": {}}
            if save_to_db:
                _save_run_metadata(conn, "losco_89_great_benchmark", result)
            return result

        catalog = fetch_catalog_atoms(
            conn, book_valid_only=True, taste_valid_only=True, include_sealed=False
        )
        judged_atom_ids = {it.atom_id for it in items}
        ungraded_pool = _dedup_entailment_groups(
            [c for c in catalog if c.atom_id not in judged_atom_ids]
        )
        # Deterministic ordering before any max_haystack cap
        ungraded_pool.sort(key=lambda c: _sha256_hex(f"losco-haystack:{c.atom_id}"))

        folds, fold_meta = _build_leak_free_folds(items, n_folds=5)
        n_folds = fold_meta["n_folds"]
        _check_zero_leakage(items, folds, n_folds, raise_err=True)

        models_to_eval: list[tuple[str, Callable[[], BaseRanker]]] = [
            ("B1_Discover_Incumbent", lambda: B1_Discover_Incumbent()),
            ("B2_FunRank_Hashed", lambda: B2_FunRank_Hashed()),
            (
                "E1_SingleStack",
                lambda: E1_SingleStack(mode="two_head_bt", use_pairwise=True, use_cached_traits=False),
            ),
        ]

        ranks_by_model: dict[str, list[int]] = {m: [] for m, _ in models_to_eval}
        sizes_by_model: dict[str, list[int]] = {m: [] for m, _ in models_to_eval}
        old_1450_needle_eligible: list[int] = []
        fold_needle_counts: list[int] = []

        for f in range(n_folds):
            tr_items = [items[i] for i in range(len(items)) if folds[i] != f]
            va_items = [items[i] for i in range(len(items)) if folds[i] == f]
            needles = [it for it in va_items if (it.canonical_grade or "").lower() == "great"]
            fold_needle_counts.append(len(needles))
            if not needles:
                continue
            tr_clusters = {it.story_cluster_id for it in tr_items if it.story_cluster_id}
            needle_ids = {it.atom_id for it in needles}
            needle_clusters = {it.story_cluster_id for it in needles if it.story_cluster_id}
            hay_candidates = [
                c for c in ungraded_pool
                if c.story_cluster_id not in tr_clusters
                and c.atom_id not in needle_ids
                and c.story_cluster_id not in needle_clusters
            ]
            max_bg = max(0, max_haystack - len(needles))
            hay_bg = hay_candidates[:max_bg]
            combined = hay_bg + needles
            combined_size = len(combined)

            for it in needles:
                old_1450_needle_eligible.append(int(it.old_1450_eligible == 1))

            tr_pairs = _filter_non_leaking_pairs(pairs, va_items)
            for name, factory in models_to_eval:
                model = factory()
                model.fit(tr_items, tr_pairs)
                preds = model.predict(combined)
                order = sorted(
                    preds,
                    key=lambda sc: (-sc.utility_score, _sha256_hex(sc.atom_id)),
                )
                rank_lookup: dict[str, int] = {}
                for rank_1idx, sc in enumerate(order, start=1):
                    if sc.atom_id in needle_ids and sc.atom_id not in rank_lookup:
                        rank_lookup[sc.atom_id] = rank_1idx
                for it in needles:
                    r = rank_lookup.get(it.atom_id, combined_size)
                    ranks_by_model[name].append(r)
                    sizes_by_model[name].append(combined_size)

        n_needles = len(old_1450_needle_eligible)
        old_eligible_cnt = sum(old_1450_needle_eligible)
        result = {
            "status": "ok",
            "created_at": _utc_now_iso(),
            "max_haystack": max_haystack,
            "ungraded_pool_size": len(ungraded_pool),
            "n_needles_evaluated": n_needles,
            "fold_needle_counts": fold_needle_counts,
            "old_1450_comparison": {
                "n_needles": n_needles,
                "n_old_1450_eligible": old_eligible_cnt,
                "recall": float(old_eligible_cnt / n_needles) if n_needles else None,
                "drop_rate": float((n_needles - old_eligible_cnt) / n_needles) if n_needles else None,
            },
            "models": {
                name: _summarize_haystack_ranks(ranks_by_model[name], sizes_by_model[name])
                for name, _ in models_to_eval
            },
        }
        if save_to_db:
            _save_run_metadata(conn, "losco_89_great_benchmark", result)
        return result
    finally:
        conn.close()


def run_characterized_pool_cv_benchmark(
    warehouse_db_path: Path,
    *,
    include_sealed: bool = False,
    save_to_db: bool = True,
) -> dict[str, Any]:
    """Unconfounded 5-fold CV strictly inside items with cached Gemini Decision 2 traits.

    Zero missingness difference between positives and negatives, isolating the true
    predictive lift of continuous Gemini Decision 2 rubric traits.
    """
    db_path = Path(warehouse_db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        ds = load_training_dataset(conn, include_sealed=include_sealed)
        all_items: list[MarketItem] = ds["items"]
        all_pairs: list[PairwisePair] = ds["pairs"]

        items = [it for it in all_items if (it.cached_8_traits_json or "").strip()]
        kept_ids = {it.atom_id for it in items}
        pairs = [p for p in all_pairs if p.winner.atom_id in kept_ids and p.loser.atom_id in kept_ids]

        if len(items) < 20:
            result = {
                "status": "insufficient_data",
                "n_items": len(items),
                "n_pairs": len(pairs),
                "models": {},
                "comparisons": {},
            }
            if save_to_db:
                _save_run_metadata(conn, "characterized_pool_cv_benchmark", result)
            return result

        folds, fold_meta = _build_leak_free_folds(items, n_folds=5)
        n_folds = fold_meta["n_folds"]
        _check_zero_leakage(items, folds, n_folds, raise_err=True)

        factories: list[tuple[str, Callable[[], BaseRanker]]] = [
            ("B1_Discover_Incumbent", lambda: B1_Discover_Incumbent()),
            ("B2_FunRank_Hashed", lambda: B2_FunRank_Hashed()),
            (
                "E1_SingleStack_NoTraits",
                lambda: E1_SingleStack(mode="two_head_bt", use_pairwise=True, use_cached_traits=False),
            ),
            (
                "E1_SingleStack_WithGeminiTraits",
                lambda: E1_SingleStack(mode="two_head_bt", use_pairwise=True, use_cached_traits=True),
            ),
        ]
        oof_scores_by_model: dict[str, dict[int, ScoreOutput]] = {name: {} for name, _ in factories}
        fold_metrics_by_model: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in factories}

        for f in range(n_folds):
            tr_idxs = [i for i in range(len(items)) if folds[i] != f]
            va_idxs = [i for i in range(len(items)) if folds[i] == f]
            tr_items = [items[i] for i in tr_idxs]
            va_items = [items[i] for i in va_idxs]
            tr_pairs = _filter_non_leaking_pairs(pairs, va_items)

            for name, factory in factories:
                model = factory()
                model.fit(tr_items, tr_pairs)
                preds = model.predict(va_items)
                for idx, sc in zip(va_idxs, preds):
                    oof_scores_by_model[name][idx] = sc
                fm = _compute_slice_metrics(va_items, preds, k=20)
                fm["fold"] = f
                fold_metrics_by_model[name].append(fm)

        model_reports: dict[str, Any] = {}
        pooled_top20_keys: dict[str, set[str]] = {}
        great_keys = {it.effective_key() for it in items if (it.canonical_grade or "").lower() == "great"}
        for name, _ in factories:
            ordered_preds = [oof_scores_by_model[name][i] for i in range(len(items))]
            pooled = _compute_slice_metrics(items, ordered_preds, k=20)
            model_reports[name] = {
                "pooled_oof": pooled,
                "per_fold": fold_metrics_by_model[name],
            }
            ranked_keys = [
                sc.item_key
                for sc in sorted(ordered_preds, key=lambda x: (-x.utility_score, _sha256_hex(x.item_key)))[:20]
            ]
            pooled_top20_keys[name] = set(ranked_keys)

        auc_with = model_reports["E1_SingleStack_WithGeminiTraits"]["pooled_oof"]["roc_auc_great_vs_keep"]
        auc_no = model_reports["E1_SingleStack_NoTraits"]["pooled_oof"]["roc_auc_great_vs_keep"]
        auc_all_with = model_reports["E1_SingleStack_WithGeminiTraits"]["pooled_oof"]["roc_auc_great_vs_all"]
        auc_all_no = model_reports["E1_SingleStack_NoTraits"]["pooled_oof"]["roc_auc_great_vs_all"]

        result = {
            "status": "ok",
            "created_at": _utc_now_iso(),
            "n_items": len(items),
            "n_great": len(great_keys),
            "n_pairs": len(pairs),
            "folds": fold_meta,
            "models": model_reports,
            "comparisons": {
                "WithGeminiTraits_vs_NoTraits": {
                    "delta_roc_auc_great_vs_keep": (
                        float(auc_with - auc_no) if (auc_with is not None and auc_no is not None) else None
                    ),
                    "delta_roc_auc_great_vs_all": (
                        float(auc_all_with - auc_all_no)
                        if (auc_all_with is not None and auc_all_no is not None)
                        else None
                    ),
                    "exact_test_top20_raw": exact_discordant_permutation_test(
                        pooled_top20_keys["E1_SingleStack_WithGeminiTraits"],
                        pooled_top20_keys["E1_SingleStack_NoTraits"],
                        great_keys,
                    ),
                }
            },
        }
        if save_to_db:
            _save_run_metadata(conn, "characterized_pool_cv_benchmark", result)
        return result
    finally:
        conn.close()


__all__ = [
    "exact_discordant_permutation_test",
    "hajek_ipw_estimate",
    "run_characterized_pool_cv_benchmark",
    "run_losco_89_great_benchmark",
    "run_single_cv_benchmark",
]
