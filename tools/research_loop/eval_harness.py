"""Evaluation harness for grouped five-fold ranking and retrieval, plus exact tests.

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
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from itertools import groupby, pairwise
from pathlib import Path
from typing import Any

from . import single_engine as engine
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
from .split_guard import subject_keys

# ---------------------------------------------------------------------------
# Statistical primitives
# ---------------------------------------------------------------------------


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def exact_discordant_permutation_test(
    a_top20: set[str],
    b_top20: set[str],
    great_keys: set[str],
) -> dict[str, Any]:
    """Exact one-sided hypergeometric tail test over discordant top-20 slots.

    Tests ``H0`` that the ``Great`` items appearing in ``(A \\ B) U (B \\ A)`` are
    distributed uniformly at random across the differing slots between A and B.
    """
    if len(set(a_top20)) != len(a_top20) or len(set(b_top20)) != len(b_top20):
        raise ValueError("duplicate item in ranking")
    return _stratified_discordance([(set(a_top20), set(b_top20))], great_keys)


def _stratified_discordance(
    cells: list[tuple[set[str], set[str]]], great_keys: set[str]
) -> dict[str, Any]:
    """Fixed-list diagnostic assuming exchangeable discordant items within fold.

    Convolve integer hypergeometric weights. Each fold preserves its own
    overlap and Great count, including a point mass when the arms agree.
    """
    seen: set[str] = set()
    dist = Counter({0: 1})
    slots = shared = common = exclusive = hits_a = hits_b = 0
    if not cells:
        raise ValueError("no rankings")
    for a, b in cells:
        if not a or len(a) != len(b) or seen & (a | b):
            raise ValueError("require disjoint folds and equal nonempty arms")
        seen.update(a | b)
        slots += len(a)
        shared += len(a & b)
        common += len(a & b & great_keys)
        n = len(a - b)
        exclusive += n
        hits_a += len((a - b) & great_keys)
        hits_b += len((b - a) & great_keys)
        successes = len((a ^ b) & great_keys)
        weights = {
            x: math.comb(successes, x) * math.comb(2 * n - successes, n - x)
            for x in range(max(0, successes - n), min(successes, n) + 1)
        }
        nxt: Counter[int] = Counter()
        for previous, mass in dist.items():
            for x, weight in weights.items():
                nxt[previous + x] += mass * weight
        dist = nxt

    denom = sum(dist.values())
    return {
        "slots_per_arm": slots,
        "a_great": common + hits_a,
        "b_great": common + hits_b,
        "delta_great": hits_a - hits_b,
        "shared_slots": shared,
        "shared_great": common,
        "discordant_a": exclusive,
        "discordant_b": exclusive,
        "discordant_great_a": hits_a,
        "discordant_great_b": hits_b,
        "p_value_one_sided": sum(v for x, v in dist.items() if x >= hits_a) / denom,
        "p_value_lower_tail": sum(v for x, v in dist.items() if x <= hits_a) / denom,
        "p_value_two_sided": sum(
            v
            for x, v in dist.items()
            if abs(2 * x - hits_a - hits_b) >= abs(hits_a - hits_b)
        )
        / denom,
    }


def paired_yield(labels, rankings):
    """Compare frozen orders on one already checked grader, shape and pool.

    Compare one pooled top fifth and the top twenty. Keep the realized order,
    even at a tie. Bounds vary the two cutoffs independently and do not make
    assumptions about how either method breaks ties.
    """
    from itertools import combinations

    n = len(labels)
    grades = ("great", "keep", "dull", "fix", "drop")
    if any(g not in grades for g in labels.values()):
        raise ValueError("expected only ordinal judgments")
    for order in rankings.values():
        if len(order) != n or {key for key, _ in order} != labels.keys():
            raise ValueError("paired ranks require one complete common pool")
        if not all(type(s) in (int, float) and math.isfinite(s) for _, s in order):
            raise ValueError("invalid frozen score")

    def counts(keys):
        by_grade = Counter(labels[key] for key in keys)
        return {
            **{g: by_grade[g] for g in grades},
            "playable": by_grade["great"] + by_grade["keep"],
        }

    def bounds(order, k):
        # A diversity policy can override score order. Never re-rank it.
        if any(x[1] < y[1] for x, y in pairwise(order)):
            return None
        boundary = order[k - 1][1]
        above = [key for key, s in order if s > boundary]
        tied = [key for key, s in order if s == boundary]
        sure, possible = counts(above), counts(tied)
        room = k - len(above)
        return {
            "splits_tie": room < len(tied),
            "range": {
                g: [
                    sure[g] + max(0, room - (len(tied) - possible[g])),
                    sure[g] + min(room, possible[g]),
                ]
                for g in sure
            },
        }

    comparisons = []
    great = {key for key, grade in labels.items() if grade == "great"}
    for cutoff, k in (("top_fifth_floor", n // 5), ("top20", 20)):
        if not 0 < k <= n:
            continue
        picks = {
            name: {key for key, _ in order[:k]} for name, order in rankings.items()
        }
        ranges = {name: bounds(order, k) for name, order in rankings.items()}
        for base, candidate in combinations(rankings, 2):
            old, new = picks[base], picks[candidate]
            added, removed = counts(new - old), counts(old - new)
            old_bounds, new_bounds = ranges[base], ranges[candidate]
            sensitivity = None
            if old_bounds is not None and new_bounds is not None:
                sensitivity = {
                    "splits_tie": old_bounds["splits_tie"] or new_bounds["splits_tie"],
                    "net_bounds": {
                        g: [
                            new_bounds["range"][g][0] - old_bounds["range"][g][1],
                            new_bounds["range"][g][1] - old_bounds["range"][g][0],
                        ]
                        for g in added
                    },
                }
            exact = exact_discordant_permutation_test(new, old, great)
            comparisons.append(
                {
                    "baseline": base,
                    "challenger": candidate,
                    "cutoff": cutoff,
                    "slots": k,
                    "shared_slots": len(new & old),
                    "shared": counts(new & old),
                    "added": added,
                    "removed": removed,
                    "challenger_minus_baseline": {
                        g: added[g] - removed[g] for g in added
                    },
                    "score_ties": sensitivity,
                    "p_more_great_given_frozen_order": exact["p_value_one_sided"],
                }
            )
    return {"judged_pool_n": n, "comparisons": comparisons}


def hajek_ipw_estimate(
    values: Sequence[float],
    propensities: Sequence[float],
    clip_max: float = 25.0,
) -> float:
    """Self-normalized Hájek inverse-probability weighted mean with clipping."""
    if len(values) != len(propensities):
        raise ValueError("values and propensities must have equal length")
    if not len(values) or not math.isfinite(clip_max) or clip_max <= 0:
        raise ValueError("IPW requires observations and a finite positive weight cap")
    num = 0.0
    den = 0.0
    for v, p in zip(values, propensities):
        pc = float(p)
        if not 0.0 < pc <= 1.0 or not math.isfinite(v):
            raise ValueError("IPW requires finite outcomes and propensities in (0, 1]")
        w = min(1.0 / pc, float(clip_max))
        num += w * float(v)
        den += w
    return float(num / den) if den > 0.0 else 0.0


def _validate_binary(y_true: Sequence[int], scores: Sequence[float]) -> None:
    if len(y_true) != len(scores) or any(y not in (0, 1) for y in y_true):
        raise ValueError("require one score per binary target")
    if not all(map(math.isfinite, scores)):
        raise ValueError("scores must be finite")


def _roc_auc(y_true: Sequence[int], scores: Sequence[float]) -> float | None:
    """Exact tie-aware ROC-AUC using average-rank Mann-Whitney U statistic."""
    _validate_binary(y_true, scores)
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


def judged_prefixes(ordered):
    """Aggregate early yield in frozen rank order, with bounds for cutoff ties.

    Each input is (grade, utility). Only a complete, checked, single-judge
    pool is appropriate. Mean Great rank uses midranks, including ties
    among positives. No grade is inferred from utility.
    """
    from collections import Counter

    n = len(ordered)
    positives = sum(g == "great" for g, _ in ordered)
    auc = _roc_auc([int(g == "great") for g, _ in ordered], [s for _, s in ordered])
    # Each negative ahead of a Great adds a rank, half a rank on a tie.
    mean_rank = None
    if positives:
        mean_rank = (positives + 1) / 2
        if auc is not None:
            mean_rank += (n - positives) * (1 - auc)
    result = {"great_mean_midrank": mean_rank, "cutoffs": {}}
    for k in (5, 10, 20):
        if n < k:
            continue
        counts = Counter(g for g, _ in ordered[:k])
        out = {
            "counts": dict(counts),
            # Upper bound if the selector could reorder this judged pool
            # perfectly. It says nothing about unseen inventory.
            "great_pool_ceiling": min(k, positives),
            "great_reorder_headroom": min(k, positives) - counts["great"],
            "great_precision": counts["great"] / k,
            "great_recall": counts["great"] / positives if positives else None,
        }
        # Rank policies with explicit diversity constraints need not be
        # monotone in utility. Do not treat them as score-sorted lists.
        if all(a[1] >= b[1] for a, b in pairwise(ordered)):
            boundary = ordered[k - 1][1]
            above = [g for g, s in ordered if s > boundary]
            tied = [g for g, s in ordered if s == boundary]
            room = k - len(above)
            certain = above.count("great")
            good = tied.count("great")
            out["great_cutoff_range"] = [
                certain + max(0, room - (len(tied) - good)),
                certain + min(room, good),
            ]
        result["cutoffs"][str(k)] = out
    return result


def _average_precision(y_true: Sequence[int], scores: Sequence[float]) -> float | None:
    """Exact Average Precision (area under step PR curve)."""
    _validate_binary(y_true, scores)
    n_pos = sum(y_true)
    if n_pos == 0:
        return None
    # A single threshold admits every tied item together.
    total = tp = 0
    ap_sum = 0.0
    for _, group in groupby(
        sorted(zip(scores, y_true), reverse=True), key=lambda row: row[0]
    ):
        labels = [y for _, y in group]
        total += len(labels)
        positives = sum(labels)
        tp += positives
        ap_sum += positives * tp / total
    return float(ap_sum / n_pos)


def _validate_probs(y_true: Sequence[int], probs: Sequence[float]) -> None:
    _validate_binary(y_true, probs)
    if any(not 0 <= p <= 1 or isinstance(p, bool) for p in probs):
        raise ValueError("probabilities must be on a 0–1 scale")


def _brier_score(y_true: Sequence[int], probs: Sequence[float]) -> float | None:
    _validate_probs(y_true, probs)
    if not len(y_true):
        return None
    return float(
        sum((float(p) - float(y)) ** 2 for y, p in zip(y_true, probs)) / len(y_true)
    )


def _ece_10bin(
    y_true: Sequence[int], probs: Sequence[float], n_bins: int = 10
) -> float | None:
    _validate_probs(y_true, probs)
    if n_bins < 1:
        raise ValueError("expected a positive number of bins")
    n = len(y_true)
    if n == 0:
        return None
    bins: list[list[tuple[int, float]]] = [[] for _ in range(n_bins)]
    for y, p in zip(y_true, probs):
        pc = float(p)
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


def _save_run_metadata(
    conn: sqlite3.Connection, key: str, payload: dict[str, Any]
) -> None:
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


def _pair_items(pairs: Sequence[PairwisePair]) -> list[MarketItem]:
    return [item for pair in pairs for item in (pair.winner, pair.loser)]


def _held_out_tokens(
    val_items: Sequence[MarketItem],
    endpoints: Sequence[MarketItem],
) -> set[tuple[str, str]]:
    """Expand aliases through endpoint identities, never through a preference edge."""
    neighbors: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for item in endpoints:
        tokens = tuple(engine._identity_tokens(item))
        if tokens:
            root = tokens[0]
            for token in tokens[1:]:
                neighbors[root].add(token)
                neighbors[token].add(root)
    blocked = {token for it in val_items for token in engine._identity_tokens(it)}
    todo = list(blocked)
    while todo:
        token = todo.pop()
        for other in neighbors.get(token, ()):
            if other not in blocked:
                blocked.add(other)
                todo.append(other)
    return blocked


def _build_leak_free_folds(
    items: Sequence[MarketItem],
    n_folds: int = 5,
    *,
    pairs: Sequence[PairwisePair] = (),
) -> tuple[list[int], dict[str, Any]]:
    folds, meta, _ = _partition(items, pairs, n_folds)
    return folds, meta


def _partition(
    items: Sequence[MarketItem],
    pairs: Sequence[PairwisePair],
    n_folds: int = 5,
) -> tuple[list[int], dict[str, Any], dict[str, int]]:
    """Partition both preference endpoints, including those without an ordinal grade."""
    if not items:
        return [], {"strategy": "empty", "n_folds": 0}, {}
    endpoints = _pair_items(pairs)
    all_items = [*items, *endpoints]
    if n_folds < 2 or any(it.is_sealed_eval for it in all_items):
        raise ValueError("require at least two development folds and no sealed records")
    assigned = [it.cv_fold if it.cv_fold is not None else -1 for it in all_items]
    strategy = "existing_verified"
    if not _check_zero_leakage(all_items, assigned, n_folds, raise_err=False):
        assigned = engine._make_group_folds(all_items, n_folds=n_folds)
        strategy = "label_blind_components"
        _check_zero_leakage(all_items, assigned, len(set(assigned)))
    # A component containing only preferences contributes no ordinal evaluation.
    raw = assigned[: len(items)]
    occupied = {f: i for i, f in enumerate(sorted(set(raw)))}
    folds = [occupied[f] for f in raw]
    membership = {it.atom_id: occupied.get(f, -1) for it, f in zip(all_items, assigned)}
    counts = Counter(folds)
    meta = {
        "strategy": strategy,
        "n_folds": len(occupied),
        "fold_sizes": [counts[f] for f in range(len(occupied))],
    }
    return folds, meta, membership


def _check_zero_leakage(
    items: Sequence[MarketItem],
    folds: Sequence[int],
    n_folds: int,
    *,
    pairs: Sequence[PairwisePair] = (),
    raise_err: bool = True,
) -> bool:
    endpoints = _pair_items(pairs)
    valid = (
        len(items) == len(folds)
        and n_folds > 0
        and set(folds) == set(range(n_folds))
        and not any(it.is_sealed_eval for it in [*items, *endpoints])
    )
    if valid:
        for f in range(n_folds):
            blocked = _held_out_tokens(
                [it for it, fold in zip(items, folds) if fold == f], endpoints
            )
            if any(
                not blocked.isdisjoint(engine._identity_tokens(it))
                for it, fold in zip(items, folds)
                if fold != f
            ):
                valid = False
                break
    if not valid and raise_err:
        raise AssertionError("invalid CV partition or shared identity across folds")
    return valid


def _filter_non_leaking_pairs(
    pairs: Sequence[PairwisePair],
    val_items: Sequence[MarketItem],
    *,
    membership: dict[str, int] | None = None,
) -> list[PairwisePair]:
    """An overlap on either endpoint removes the entire preference."""
    candidates = [
        pair
        for pair in pairs
        if all(_eligible_single(it) for it in (pair.winner, pair.loser))
        and pair.winner.atom_id != pair.loser.atom_id
    ]
    if membership is not None:
        held = {membership[it.atom_id] for it in val_items}
        candidates = [
            pair
            for pair in candidates
            if all(
                membership[ep.atom_id] not in held for ep in (pair.winner, pair.loser)
            )
        ]
    blocked = _held_out_tokens(val_items, _pair_items(candidates))
    return [
        pair
        for pair in candidates
        if all(
            blocked.isdisjoint(engine._identity_tokens(it))
            for it in (pair.winner, pair.loser)
        )
    ]


def _eligible_single(it: MarketItem) -> bool:
    return (
        not it.is_sealed_eval
        and it.book_valid == 1
        and it.event_linked == 0
        and it.taste_valid == 1
        and it.atom_kind in {"binary_market", "field_market"}
        and bool(it.atom_id.strip())
        and it.surface in {"", "label_triage", "label_fun_choice"}
    )


_ORDINAL = {"great": 2, "keep": 1, "dull": 0, "fix": None, "drop": None}


def _check_items(items: Sequence[MarketItem], *, graded: bool = True) -> None:
    if len({it.atom_id for it in items}) != len(items) or len(
        {it.effective_key() for it in items}
    ) != len(items):
        raise ValueError("duplicate evaluation units")
    if not all(map(_eligible_single, items)):
        raise ValueError("only valid development singles may be scored")
    if graded and any(
        it.surface not in {"", "label_triage"}
        or it.population_regime == "discover_slate"
        or it.population_regime.startswith("prospective_")
        or it.canonical_grade not in _ORDINAL
        or it.ordinal_target != _ORDINAL[it.canonical_grade]
        for it in items
    ):
        raise ValueError("missing, inconsistent or incomparable taste grade")


def _blind_item(it: MarketItem) -> MarketItem:
    """Never pass a held-out answer or a judgment-dependent feature to predict()."""
    return replace(
        it,
        judgment_uid=None,
        canonical_grade=None,
        ordinal_target=None,
        sample_weight=1.0,
        sampling_propensity=None,
        population_regime="",
        surface="",
        slate_id="",
        cv_fold=None,
    )


def _validate_scores(
    items: Sequence[MarketItem], scores: Sequence[ScoreOutput]
) -> None:
    if len(items) != len(scores) or any(
        it.atom_id != sc.atom_id or it.effective_key() != sc.item_key
        for it, sc in zip(items, scores)
    ):
        raise ValueError("missing or misaligned predictions")

    def valid_probability(p):
        return type(p) in (float, int) and 0.0 <= p <= 1.0

    def valid_targets(sc):
        if sc.model_id == "B2_FunRank_Hashed":
            return sc.p_playable is None and sc.p_great_given_playable is None
        return valid_probability(sc.p_playable) and valid_probability(
            sc.p_great_given_playable
        )

    if any(
        not math.isfinite(sc.utility_score)
        or not valid_probability(sc.p_great)
        or not valid_targets(sc)
        or sc.predicted_grade not in _ORDINAL
        for sc in scores
    ):
        raise ValueError("invalid utility, grade or probability")


def _raw_top(scores: Sequence[ScoreOutput], k: int) -> list[ScoreOutput]:
    return sorted(scores, key=lambda sc: (-sc.utility_score, _sha256_hex(sc.item_key)))[
        :k
    ]


# ---------------------------------------------------------------------------
# Metric computation
# ---------------------------------------------------------------------------


def _compute_slice_metrics(
    items: Sequence[MarketItem],
    scores: Sequence[ScoreOutput],
    *,
    k: int = 20,
) -> dict[str, Any]:
    _check_items(items)
    _validate_scores(items, scores)
    if not items:
        return {}
    if k <= 0:
        raise ValueError("top-k must be positive")
    by_idx = list(zip(items, scores))
    item_by_key = {it.effective_key(): it for it in items}
    top_k = [(item_by_key[sc.item_key], sc) for sc in _raw_top(scores, k)]
    top_k_div = [
        (item_by_key[sc.item_key], sc) for sc in select_diverse_topk(scores, k=k)
    ]

    y_great = [
        1 if (it.canonical_grade or "").lower() == "great" else 0 for it, _ in by_idx
    ]
    y_prob = [sc.p_great for _, sc in by_idx]
    y_util = [sc.utility_score for _, sc in by_idx]

    gk_pairs = [
        (1 if (it.canonical_grade or "").lower() == "great" else 0, sc.utility_score)
        for it, sc in by_idx
        if (it.canonical_grade or "").lower() in {"great", "keep"}
    ]
    gk_y = [p[0] for p in gk_pairs]
    gk_s = [p[1] for p in gk_pairs]

    def _grade_counts(
        slice_rows: Sequence[tuple[MarketItem, ScoreOutput]],
    ) -> dict[str, Any]:
        counts = Counter(it.canonical_grade for it, _ in slice_rows)
        # Missing aliases are unknown, not evidence of distinct subjects.
        subjects: list[set[str]] = []
        n_known = 0
        for it, _ in slice_rows:
            names = subject_keys(it.alias_subject_id) | subject_keys(it.primary_entity)
            if not names:
                continue
            n_known += 1
            matches = [group for group in subjects if not names.isdisjoint(group)]
            for group in matches:
                names.update(group)
                subjects.remove(group)
            subjects.append(names)
        return {
            **{grade: counts[grade] for grade in _ORDINAL},
            "great_or_keep": counts["great"] + counts["keep"],
            "unique_subjects": len(subjects),
            "known_subject_slots": n_known,
            "diversity_ratio": len(subjects) / n_known if n_known else None,
        }

    raw_tk = _grade_counts(top_k)
    div_tk = _grade_counts(top_k_div)
    total_great = sum(y_great)
    metrics = {
        "n": len(items),
        "n_great": total_great,
        "n_keep": len(gk_y) - total_great,
        "n_dull": sum(it.canonical_grade == "dull" for it in items),
        "n_fix": sum(it.canonical_grade == "fix" for it in items),
        "n_drop": sum(it.canonical_grade == "drop" for it in items),
        "slots_at_20": len(top_k),
        "keep_at_20": raw_tk["keep"],
        "fix_at_20": raw_tk["fix"],
        "drop_at_20": raw_tk["drop"],
        "great_precision_at_20": raw_tk["great"] / len(top_k),
        "great_recall_at_20": raw_tk["great"] / total_great if total_great else None,
        "diverse_slots_at_20": len(top_k_div),
        "diverse_fill_rate": len(top_k_div) / k,
        "diverse_keep_at_20": div_tk["keep"],
        "diverse_fix_at_20": div_tk["fix"],
        "diverse_drop_at_20": div_tk["drop"],
        "raw_known_subject_slots": raw_tk["known_subject_slots"],
        "diverse_known_subject_slots": div_tk["known_subject_slots"],
        "diverse_unique_subjects_filled": div_tk["unique_subjects"],
        "diverse_unique_subjects_at_20": div_tk["unique_subjects"],
        "diverse_great_precision_at_20": (
            div_tk["great"] / len(top_k_div) if top_k_div else None
        ),
        "diverse_great_recall_at_20": (
            div_tk["great"] / total_great if total_great else None
        ),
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
    # A fold with 12 slots cannot supply a per-20 outcome. Keep its AUC
    # and actual slot count, but never mix truncated lists into means.
    for key in metrics:
        if key.endswith("_at_20") and not key.endswith("slots_at_20"):
            selected = top_k_div if key.startswith("diverse_") else top_k
            if len(selected) != k:
                metrics[key] = None
    return metrics


_Factory = tuple[str, Callable[[], BaseRanker]]
_STACK = "E1_SingleStack"
_WITH_TRAITS = "E1_SingleStack_WithGeminiTraits"
_NO_TRAITS = "E1_SingleStack_NoTraits"


def _model_factories(
    *, characterized: bool = False, tier1: bool = False, retrieval: bool = False
) -> list[_Factory]:
    """Vary one feature set at a time, keeping B2 a text-only comparator."""

    def stack(*, b2: bool, cached: bool = False, dense: bool = False) -> E1_SingleStack:
        return E1_SingleStack(
            mode="two_head_bt",
            use_pairwise=True,
            use_cached_traits=cached,
            use_b2_stack=b2,
            use_tier1=dense,
        )

    factories: list[_Factory] = [
        ("B1_Discover_Incumbent", B1_Discover_Incumbent),
        ("B2_FunRank_Hashed", B2_FunRank_Hashed),
        (
            "E1_Unstacked",
            lambda: stack(
                b2=False, cached=characterized, dense=tier1 and not characterized
            ),
        ),
        (
            _WITH_TRAITS if characterized else _STACK,
            lambda: stack(
                b2=True, cached=characterized, dense=tier1 and not characterized
            ),
        ),
    ]
    if characterized or tier1:
        factories.extend(
            [
                (_NO_TRAITS, lambda: stack(b2=True)),
                ("E1_Unstacked_NoTraits", lambda: stack(b2=False)),
            ]
        )
    if characterized and tier1:
        factories.extend(
            [
                (_STACK, lambda: stack(b2=True, dense=True)),
                ("E1_Unstacked_Tier1", lambda: stack(b2=False, dense=True)),
            ]
        )
    if not characterized and not retrieval:
        factories.extend(
            [
                ("B0_Random", B0_Random),
                (
                    "E1_SingleBinary_Ablation",
                    lambda: E1_SingleStack(
                        mode="single_binary",
                        use_pairwise=False,
                        use_cached_traits=False,
                        use_b2_stack=False,
                    ),
                ),
            ]
        )
    return factories


def _load_dev_catalog(conn: sqlite3.Connection) -> list[MarketItem]:
    catalog = fetch_catalog_atoms(
        conn, book_valid_only=True, taste_valid_only=True, include_sealed=False
    )
    singles = [it for it in catalog if _eligible_single(it)]
    _check_items(singles, graded=False)
    return singles


def _without_tier1(item: MarketItem) -> MarketItem:
    """Mask mixed semantic versions uniformly, including diversity metadata."""
    return replace(
        item,
        model_version="",
        extra_json=None,
        embedding_f32=None,
        primary_entity=None,
        primary_entity_type=None,
        secondary_entity=None,
        macro_domain=None,
        life_domain=None,
        geo_anchor=None,
        predicate_family=None,
        unaided_prior_p=None,
        **dict.fromkeys(
            (*engine.UNIFORM_PSYCH_FIELDS, *engine.PARTIAL_CACHED_TRAIT_FIELDS)
        ),
    )


def _feature_coverage(rows):
    """Before masking. Count identities, never emit keys, titles or grades."""
    distinct = {it.atom_id: it for it in rows}
    n = len(distinct)
    sources = Counter()
    complete = vectors = cached = 0
    for it in distinct.values():
        version = it.model_version or ""
        source = (
            "tier1"
            if version.startswith("tier1:")
            else "embedding_only"
            if version.startswith("embedding-only:")
            else "other"
            if version
            else "unversioned"
        )
        sources[source] += 1
        vectors += bool(it.embedding_f32)
        cached += engine.complete_cached_traits(it)
        complete += engine.complete_tier1([it])
    return {
        "identities": n,
        "missing_vector": n - vectors,
        "missing_or_invalid_tier1": n - complete,
        "missing_cached_traits": n - cached,
        "source_counts": dict(sources),
    }


def _same_transforms(rows):
    """A judged target cannot have an enriched private copy of its catalog features."""
    seen = {}
    for it in rows:
        signature = (
            it.embedding_f32,
            it.extra_json,
            it.macro_domain,
            it.predicate_family,
            it.unaided_prior_p,
            *(
                getattr(it, field)
                for field in (
                    *engine.UNIFORM_PSYCH_FIELDS,
                    *engine.PARTIAL_CACHED_TRAIT_FIELDS,
                )
            ),
        )
        if seen.setdefault(it.atom_id, signature) != signature:
            return False
    return True


def _fit_mode(model):
    if not isinstance(model, E1_SingleStack):
        return "baseline"
    if model.use_tier1 != model._use_dense_embeddings:
        raise ValueError("mixed feature mode in fitted model")
    return (
        "tier1"
        if model.use_tier1
        else "text_and_cached"
        if model.use_cached_traits
        else "text"
    )


def _prepare_features(
    conn: sqlite3.Connection,
    items: list[MarketItem],
    pairs: list[PairwisePair],
    catalog: list[MarketItem] | None = None,
) -> tuple[list[MarketItem], list[PairwisePair], list[MarketItem], bool]:
    inputs = [*items, *_pair_items(pairs)]
    has_tier1 = any((it.model_version or "").startswith("tier1:") for it in inputs)
    if catalog is None:
        catalog = _load_dev_catalog(conn) if has_tier1 else []
    combined = [*inputs, *catalog]
    if catalog and engine.complete_tier1(combined) and _same_transforms(combined):
        return items, pairs, catalog, True
    if has_tier1 or any(
        (it.model_version or "").startswith("tier1:") for it in catalog
    ):
        items = [_without_tier1(it) for it in items]
        pairs = [
            replace(
                pair,
                winner=_without_tier1(pair.winner),
                loser=_without_tier1(pair.loser),
            )
            for pair in pairs
        ]
        catalog = [_without_tier1(it) for it in catalog]
    return items, pairs, catalog, False


def _open_warehouse(
    path: Path, *, include_sealed: bool, save_to_db: bool
) -> sqlite3.Connection:
    if include_sealed:
        raise ValueError("sealed records cannot be used in development benchmarks")
    uri = Path(path).resolve().as_uri() + ("?mode=rw" if save_to_db else "?mode=ro")
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN")
        if (
            conn.execute(
                "SELECT count(DISTINCT snapshot_id) FROM market_atoms WHERE is_sealed_eval = 0"
            ).fetchone()[0]
            > 1
        ):
            raise ValueError(
                "select a single catalog snapshot before running benchmarks"
            )
    except Exception:
        conn.close()
        raise
    return conn


def _compare_models(
    a: dict[str, Any],
    b: dict[str, Any],
    a_scores: list[ScoreOutput],
    b_scores: list[ScoreOutput],
    great_keys: set[str],
    membership: dict[str, int],
) -> dict[str, Any]:
    """Count and test the same unique units. An underfilled arm gets no top-20 test."""

    units = {(sc.atom_id, sc.item_key) for sc in a_scores}
    if (
        len(units) != len(a_scores)
        or len(units) != len(b_scores)
        or units != {(sc.atom_id, sc.item_key) for sc in b_scores}
        or len({key for _, key in units}) != len(units)
        or len({atom for atom, _ in units}) != len(units)
        or not great_keys <= {key for _, key in units}
        or len(a["per_fold"]) != len(b["per_fold"])
        or any(
            x.get("fold") != y.get("fold") for x, y in zip(a["per_fold"], b["per_fold"])
        )
    ):
        raise ValueError("paired reports require exactly the same units and folds")

    ids = {atom for atom, _ in units}
    folds = [row["fold"] for row in a["per_fold"]]
    if (
        set(membership) != ids
        or len(set(folds)) != len(folds)
        or not folds
        or set(membership.values()) != set(folds)
    ):
        raise ValueError("missing or inconsistent evaluation folds")

    def split(scores):
        grouped = defaultdict(list)
        for sc in scores:
            grouped[membership[sc.atom_id]].append(sc)
        return grouped

    arms = split(a_scores), split(b_scores)
    for idx, fold in enumerate(folds):
        x, y = a["per_fold"][idx], b["per_fold"][idx]
        actual = arms[0][fold]
        if (
            any(x[k] != y[k] for k in ("n", "n_great", "n_keep"))
            or x["n"] != len(actual)
            or x["n_great"] != sum(sc.item_key in great_keys for sc in actual)
        ):
            raise ValueError("inconsistent fold support")

    def test(diverse: bool) -> dict[str, Any]:
        select = select_diverse_topk if diverse else _raw_top
        metric = "diverse_great_at_20" if diverse else "great_at_20"
        cells = []
        for idx, fold in enumerate(folds):
            left, right = (
                {sc.item_key for sc in select(arm[fold], 20)} for arm in arms
            )
            if len(left) != 20 or len(right) != 20:
                return {
                    "status": "insufficient_slots",
                    "fold": fold,
                    "slots_a": len(left),
                    "slots_b": len(right),
                }
            for report, chosen in ((a, left), (b, right)):
                local = report["per_fold"][idx]
                if local[metric] != len(chosen & great_keys):
                    raise ValueError("inconsistent fold count or selection")
            cells.append((left, right))
        result = _stratified_discordance(cells, great_keys)
        return {
            **result,
            "folds": len(cells),
            "a_great_per_20": result["a_great"] / len(cells),
            "b_great_per_20": result["b_great"] / len(cells),
            "delta_per_20": result["delta_great"] / len(cells),
        }

    def delta(key: str) -> float | None:
        # Count only positive-negative comparisons made by a single fitted ranker.
        changes = []
        weights = []
        for x, y in zip(a["per_fold"], b["per_fold"], strict=True):
            if x[key] is None or y[key] is None:
                return None
            negatives = x["n_keep"] if key.endswith("_keep") else x["n"] - x["n_great"]
            weight = x["n_great"] * negatives
            if not weight:
                return None
            changes.append(weight * (x[key] - y[key]))
            weights.append(weight)
        return math.fsum(changes) / sum(weights)

    key = "roc_auc_great_vs_keep"
    comparable = [
        (x[key], y[key])
        for x, y in zip(a["per_fold"], b["per_fold"])
        if x[key] is not None and y[key] is not None
    ]
    return {
        "exact_test_top20_raw": test(False),
        "exact_test_top20_diverse": test(True),
        "aggregation": "within_fold",
        "auc_weight": "positive_negative_pairs",
        "delta_roc_auc_great_vs_keep": delta(key),
        "delta_roc_auc_great_vs_all": delta("roc_auc_great_vs_all"),
        "fold_wtl_auc_great_vs_keep": {
            "wins": sum(x > y for x, y in comparable),
            "ties": sum(x == y for x, y in comparable),
            "losses": sum(x < y for x, y in comparable),
            "unavailable": len(a["per_fold"]) - len(comparable),
        },
    }


def _cv_report(
    conn: sqlite3.Connection, *, characterized: bool, grader_id: str | None = None
) -> dict[str, Any]:
    ds = load_training_dataset(conn, include_sealed=False, grader_id=grader_id)
    items, pairs = ds["items"], ds["pairs"]
    _check_items(items)
    if characterized:
        items = [it for it in items if engine.complete_cached_traits(it)]
        kept = {it.atom_id for it in items}
        pairs = [
            pair
            for pair in pairs
            if all(
                it.atom_id in kept and engine.complete_cached_traits(it)
                for it in (pair.winner, pair.loser)
            )
        ]
    if not all(_eligible_single(it) for it in _pair_items(pairs)):
        raise ValueError("invalid preference endpoint")

    great_keys = {it.effective_key() for it in items if it.canonical_grade == "great"}
    folds, fold_meta, membership = _partition(items, pairs)
    n_folds = fold_meta["n_folds"]
    result: dict[str, Any] = {
        "status": "insufficient_data",
        "evidence": "retrospective_development_cv",
        "created_at": _utc_now_iso(),
        "include_sealed": False,
        "n_items": len(items),
        "n_great": len(great_keys),
        "n_pairs": len(pairs),
        "folds": fold_meta,
        "models": {},
        "comparisons": {},
    }
    if characterized:
        result["excluded_incomplete_traits"] = len(ds["items"]) - len(items)
        result["admitted_missing_traits"] = sum(
            not engine.complete_cached_traits(it) for it in items
        )
    else:
        eligible = sum(
            it.old_1450_eligible == 1 for it in items if it.canonical_grade == "great"
        )
        dropped = len(great_keys) - eligible
        result["dataset_stats"] = ds["stats"]
        result["old_1450_audit"] = {
            "n_historical_greats": len(great_keys),
            "n_old_1450_eligible": eligible,
            "n_dropped_by_old_1450": dropped,
            "drop_rate": dropped / len(great_keys) if great_keys else None,
        }
    if (
        len(items) < (20 if characterized else 5)
        or n_folds < 2
        or len(great_keys) in (0, len(items))
    ):
        return result

    raw = items
    raw_endpoints = _pair_items(pairs)
    catalog = (
        _load_dev_catalog(conn)
        if any(
            (it.model_version or "").startswith("tier1:")
            for it in [*items, *raw_endpoints]
        )
        else []
    )
    result["feature_coverage"] = {
        "train_and_test": _feature_coverage(items),
        "preference_endpoints": _feature_coverage(raw_endpoints),
        "catalog": _feature_coverage(catalog) if catalog else None,
    }
    items, pairs, _, tier1 = _prepare_features(conn, items, pairs, catalog)
    factories = _model_factories(characterized=characterized, tier1=tier1)
    out: dict[str, dict[int, ScoreOutput]] = {name: {} for name, _ in factories}
    by_fold: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in factories}
    pair_counts = []
    support = []
    fallbacks = {name: {"great": [], "playable": []} for name, _ in factories}
    for f in range(n_folds):
        train = [it for it, fold in zip(items, folds) if fold != f]
        idxs = [idx for idx, fold in enumerate(folds) if fold == f]
        held = [items[i] for i in idxs]
        train_pairs = _filter_non_leaking_pairs(pairs, held, membership=membership)
        pair_counts.append(len(train_pairs))
        left = Counter(it.canonical_grade for it in train)
        right = Counter(it.canonical_grade for it in held)
        support.append(
            {
                "fold": f,
                "held_coverage": _feature_coverage(raw[i] for i in idxs),
                "train": dict(left),
                "held": dict(right),
                "great_keep_pairs": right["great"] * right["keep"],
                "great_rest_pairs": right["great"] * (len(held) - right["great"]),
                "train_great_keep": bool(left["great"] and left["keep"]),
                "train_great_rest": 0 < left["great"] < len(train),
            }
        )
        for name, factory in factories:
            model = factory()
            model.fit(train, train_pairs)
            if isinstance(model, E1_SingleStack):
                if model._head_great_w is None:
                    fallbacks[name]["great"].append(f)
                if model._head_play_w is None:
                    fallbacks[name]["playable"].append(f)
            preds = model.predict([_blind_item(it) for it in held])
            metrics = _compute_slice_metrics(held, preds)
            by_fold[name].append(
                {
                    **metrics,
                    "fold": f,
                    "fit_mode": _fit_mode(model),
                    "common_predictions": len(preds),
                }
            )
            out[name].update(zip(idxs, preds))
    ordered = {
        name: [preds[idx] for idx in range(len(items))] for name, preds in out.items()
    }
    reports: dict[str, Any] = {}
    comparable = sum(
        s["great_keep_pairs"] > 0 and s["train_great_keep"] for s in support
    )
    comparable_rest = sum(
        s["great_rest_pairs"] > 0 and s["train_great_rest"] for s in support
    )
    supported = bool(
        comparable
        and all(s["train_great_keep"] for s in support)
        and not any(x["great"] for x in fallbacks.values())
    )
    supported_rest = bool(
        comparable_rest
        and all(s["train_great_rest"] for s in support)
        and not any(x["great"] for x in fallbacks.values())
    )
    result["class_support"] = {
        "folds": support,
        "great_keep_comparable_folds": comparable,
        "great_rest_comparable_folds": comparable_rest,
        "great_keep_supported": supported,
        "great_rest_supported": supported_rest,
    }
    for name, scores in ordered.items():
        pooled = _compute_slice_metrics(items, scores)
        # A single-class fold can have a different score offset even for
        # identical predictions within it. Never interpret offsets as ranking.
        if not supported:
            pooled["roc_auc_great_vs_keep"] = None
        if not supported_rest:
            pooled["roc_auc_great_vs_all"] = None
            pooled["average_precision_great"] = None
        pairs_auc = []
        for fm, counts in zip(by_fold[name], support, strict=True):
            if not counts["train_great_keep"] or fm["fold"] in fallbacks[name]["great"]:
                fm["roc_auc_great_vs_keep"] = None
            if (
                not counts["great_rest_pairs"]
                or not counts["train_great_rest"]
                or fm["fold"] in fallbacks[name]["great"]
            ):
                fm["roc_auc_great_vs_all"] = fm["average_precision_great"] = None
            if fm["roc_auc_great_vs_keep"] is not None:
                pairs_auc.append(
                    (counts["great_keep_pairs"], fm["roc_auc_great_vs_keep"])
                )
        reports[name] = {
            "fallback_folds": fallbacks[name],
            "fallback_counts": {k: len(v) for k, v in fallbacks[name].items()},
            "within_fold_great_keep_auc": (
                sum(n * v for n, v in pairs_auc) / sum(n for n, v in pairs_auc)
                if pairs_auc
                else None
            ),
            "pooled_oof": pooled,
            "pooled_ranking_use": "diagnostic_only",
            "per_fold": by_fold[name],
            "mean_per_fold": {
                k: (
                    None
                    if k.endswith("_at_20")
                    and any(fm[k] is None for fm in by_fold[name])
                    else _mean_ignore_none([fm[k] for fm in by_fold[name]])
                )
                for k in pooled
            },
        }
    evaluation_folds = {it.atom_id: f for it, f in zip(items, folds, strict=True)}
    comparisons = {}
    for primary in (_WITH_TRAITS, _STACK) if supported and supported_rest else ():
        if primary not in reports:
            continue
        for name, reference in reports.items():
            if name in {primary, "B0_Random"}:
                continue
            if primary == _WITH_TRAITS and name in {_STACK, "E1_Unstacked_Tier1"}:
                continue
            key = (
                "WithGeminiTraits_vs_NoTraits"
                if primary == _WITH_TRAITS and name == _NO_TRAITS
                else f"{primary}_vs_{name}"
            )
            comparisons[key] = _compare_models(
                reports[primary],
                reference,
                ordered[primary],
                ordered[name],
                great_keys,
                evaluation_folds,
            )
    result.update(
        status="ok" if supported and supported_rest else "insufficient_class_support",
        models=reports,
        comparisons=comparisons,
        use_cached_traits=characterized,
        use_tier1=tier1,
        folds={**fold_meta, "train_pair_counts_per_fold": pair_counts},
    )
    return result


def _run_cv(
    path: Path,
    *,
    include_sealed: bool,
    save_to_db: bool,
    characterized: bool,
    grader_id: str | None,
) -> dict[str, Any]:
    conn = _open_warehouse(path, include_sealed=include_sealed, save_to_db=save_to_db)
    try:
        result = _cv_report(conn, characterized=characterized, grader_id=grader_id)
        if save_to_db:
            key = (
                "characterized_pool_cv_benchmark"
                if characterized
                else "single_cv_benchmark"
            )
            _save_run_metadata(conn, key, result)
        return result
    finally:
        conn.close()


def run_single_cv_benchmark(
    warehouse_db_path: Path,
    *,
    include_sealed: bool = False,
    save_to_db: bool = True,
    grader_id: str | None = None,
) -> dict[str, Any]:
    """Compare single-market rankers on identical development folds."""
    return _run_cv(
        warehouse_db_path,
        include_sealed=include_sealed,
        save_to_db=save_to_db,
        grader_id=grader_id,
        characterized=False,
    )


def run_characterized_pool_cv_benchmark(
    warehouse_db_path: Path,
    *,
    include_sealed: bool = False,
    save_to_db: bool = True,
    grader_id: str | None = None,
) -> dict[str, Any]:
    """Compare cached-trait ablations only where every expected value is valid."""
    return _run_cv(
        warehouse_db_path,
        include_sealed=include_sealed,
        save_to_db=save_to_db,
        grader_id=grader_id,
        characterized=True,
    )


# ---------------------------------------------------------------------------
# Grouped five-fold retrieval. Keep the historical CLI and storage keys.
# ---------------------------------------------------------------------------


def _dedup_entailment_groups(items: Sequence[MarketItem]) -> list[MarketItem]:
    """Keep 1 representative per ``entailment_group_id`` (non-ladder haystack)."""
    best: dict[str, MarketItem] = {}
    for it in items:
        eg = it.entailment_group_id or it.atom_id
        prev = best.get(eg)
        key_it = (
            float(it.discover_incumbent_score or 0.0),
            float(it.volume_24h or 0.0),
            _sha256_hex(it.atom_id),
        )
        if prev is None:
            best[eg] = it
        else:
            key_prev = (
                float(prev.discover_incumbent_score or 0.0),
                float(prev.volume_24h or 0.0),
                _sha256_hex(prev.atom_id),
            )
            if key_it > key_prev:
                best[eg] = it
    return list(best.values())


def _summarize_haystack_ranks(
    needle_ranks: Sequence[int],
    haystack_sizes: Sequence[int],
    last_ranks: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Tie intervals are inclusive. Integrate over uniform within-score order."""
    if last_ranks is None:
        last_ranks = needle_ranks
    if len(last_ranks) != len(needle_ranks) or any(
        low > high or high > size
        for low, high, size in zip(needle_ranks, last_ranks, haystack_sizes)
    ):
        raise ValueError("invalid tied rank interval")
    if len(needle_ranks) != len(haystack_sizes) or any(
        not 1 <= r <= sz for r, sz in zip(needle_ranks, haystack_sizes)
    ):
        raise ValueError("invalid rank or missing retrieval denominator")
    spans = list(zip(needle_ranks, last_ranks, strict=True))
    mid = [(lo + hi) / 2 for lo, hi in spans]
    summary: dict[str, Any] = {
        "tie_policy": "midrank_and_uniform_expected_hits",
        "tied_targets": sum(lo != hi for lo, hi in spans),
        "n_needles": len(needle_ranks),
        "mean_haystack_size": _mean_ignore_none(haystack_sizes),
        "median_rank": _median(mid),
        "median_percentile_rank": _median(
            [r / sz for r, sz in zip(mid, haystack_sizes)]
        ),
    }
    for k in (100, 500, 1000):
        guaranteed = sum(hi <= k for _, hi in spans)
        crossing = [(lo, hi) for lo, hi in spans if lo <= k < hi]
        hits = guaranteed + math.fsum(
            (k - lo + 1) / (hi - lo + 1) for lo, hi in crossing
        )
        summary[f"cutoff_tied_targets_at_{k}"] = len(crossing)
        summary[f"guaranteed_hits_at_{k}"] = guaranteed
        summary[f"expected_hits_at_{k}"] = hits
        expected = sum(min(1.0, k / sz) for sz in haystack_sizes)
        summary[f"random_recall_at_{k}"] = (
            expected / len(needle_ranks) if needle_ranks else None
        )
        summary[f"recall_at_{k}"] = hits / len(needle_ranks) if needle_ranks else None
        summary[f"enrichment_at_{k}"] = hits / expected if expected else None
    return summary


def run_losco_89_great_benchmark(
    warehouse_db_path: Path,
    *,
    max_haystack: int = 20000,
    save_to_db: bool = True,
    grader_id: str | None = None,
) -> dict[str, Any]:
    """Five-fold held-out story retrieval against the same eligible background.

    The historical entrypoint name is retained. The report gives the observed
    number of distinct Greats, and the number of folds actually evaluated.
    """
    if max_haystack < 2:
        raise ValueError("retrieval requires a positive background")
    conn = _open_warehouse(
        warehouse_db_path, include_sealed=False, save_to_db=save_to_db
    )
    try:
        ds = load_training_dataset(conn, include_sealed=False, grader_id=grader_id)
        items: list[MarketItem] = ds["items"]
        pairs: list[PairwisePair] = ds["pairs"]
        _check_items(items)
        endpoints = _pair_items(pairs)
        if not all(_eligible_single(it) for it in endpoints):
            raise ValueError("invalid preference endpoint")
        folds, fold_meta, membership = _partition(items, pairs)
        n_folds = fold_meta["n_folds"]
        original = items
        catalog = _load_dev_catalog(conn)
        raw_catalog = {it.atom_id: it for it in catalog}
        items, pairs, catalog, tier1 = _prepare_features(conn, items, pairs, catalog)
        # The loader retains both endpoint identities even when a comparison
        # was non-decisive. No such market can be a supposedly unseen distractor.
        exposed = [*items, *_pair_items(pairs), *ds.get("atom_map", {}).values()]
        blocked = {token for it in exposed for token in engine._identity_tokens(it)}
        unexposed = [
            c for c in catalog if blocked.isdisjoint(engine._identity_tokens(c))
        ]
        ungraded_pool = _dedup_entailment_groups(unexposed)
        ungraded_pool.sort(key=lambda c: _sha256_hex(f"losco-haystack:{c.atom_id}"))
        if (
            len(items) < 5
            or n_folds < 2
            or not ungraded_pool
            or not any(it.canonical_grade == "great" for it in items)
        ):
            result = {
                "status": "insufficient_data",
                "dataset_stats": ds["stats"],
                "models": {},
            }
            if save_to_db:
                _save_run_metadata(conn, "losco_89_great_benchmark", result)
            return result

        models_to_eval = _model_factories(tier1=tier1, retrieval=True)
        # Do not silently drop a hard fold or let an unfitted prior win on ties.
        unsupported = []
        for f in range(n_folds):
            held_great = sum(
                it.canonical_grade == "great" and fold == f
                for it, fold in zip(items, folds, strict=True)
            )
            training = Counter(
                it.canonical_grade
                for it, fold in zip(items, folds, strict=True)
                if fold != f
            )
            if held_great and not (
                training["great"] and training.total() > training["great"]
            ):
                unsupported.append(
                    {"fold": f, "train": dict(training), "targets": held_great}
                )
        if unsupported:
            result = {
                "status": "insufficient_class_support",
                "unsupported_target_folds": unsupported,
                "n_needles_evaluated": 0,
                "models": {},
            }
            if save_to_db:
                _save_run_metadata(conn, "losco_89_great_benchmark", result)
            return result
        last_by_model: dict[str, list[int]] = {m: [] for m, _ in models_to_eval}
        ranks_by_model: dict[str, list[int]] = {m: [] for m, _ in models_to_eval}
        sizes_by_model: dict[str, list[int]] = {m: [] for m, _ in models_to_eval}
        old_1450_needle_eligible: list[int] = []
        fold_needle_counts: list[int] = []
        fold_sizes: list[int | None] = []
        coverage = []
        background_coverage = {}

        for f in range(n_folds):
            tr_items = [items[i] for i in range(len(items)) if folds[i] != f]
            va_items = [items[i] for i in range(len(items)) if folds[i] == f]
            needles = [
                it for it in va_items if (it.canonical_grade or "").lower() == "great"
            ]
            fold_needle_counts.append(len(needles))
            audit = {
                "fold": f,
                "train": dict(Counter(it.canonical_grade for it in tr_items)),
                "held": dict(Counter(it.canonical_grade for it in va_items)),
                "targets": _feature_coverage(
                    it
                    for i, it in enumerate(original)
                    if folds[i] == f and it.canonical_grade == "great"
                ),
                "background": None,
                "fit_modes": {},
                "common_predictions": 0,
            }
            coverage.append(audit)
            if not needles:
                fold_sizes.append(None)
                continue
            if len(needles) >= max_haystack:
                raise ValueError("haystack cap leaves no room for ungraded background")
            hay_bg = ungraded_pool[: max_haystack - len(needles)]
            if len(hay_bg) not in background_coverage:
                background_coverage[len(hay_bg)] = _feature_coverage(
                    raw_catalog[it.atom_id] for it in hay_bg
                )
            audit["background"] = background_coverage[len(hay_bg)]
            # Uniform key format and a label-independent order prevent the
            # presence or position of a historical judgment from identifying a hit.
            combined = [
                *hay_bg,
                *(replace(_blind_item(it), item_key=None) for it in needles),
            ]
            combined = [replace(it, cv_fold=None) for it in combined]
            combined.sort(key=lambda it: _sha256_hex(it.atom_id))
            _check_items(combined, graded=False)
            fold_sizes.append(len(combined))
            old_1450_needle_eligible.extend(
                int(it.old_1450_eligible == 1) for it in needles
            )
            tr_pairs = _filter_non_leaking_pairs(pairs, va_items, membership=membership)
            for name, factory in models_to_eval:
                model = factory()
                model.fit(tr_items, tr_pairs)
                preds = model.predict(combined)
                _validate_scores(combined, preds)
                audit["fit_modes"][name] = _fit_mode(model)
                audit["common_predictions"] = len(preds)
                scores = {sc.atom_id: sc.utility_score for sc in preds}
                counts = Counter(scores.values())
                intervals = {}
                offset = 0
                for value, count in sorted(counts.items(), reverse=True):
                    intervals[value] = (offset + 1, offset + count)
                    offset += count
                for it in needles:
                    lo, hi = intervals[scores[it.atom_id]]
                    ranks_by_model[name].append(lo)
                    last_by_model[name].append(hi)
                    sizes_by_model[name].append(len(combined))

        n_needles = len(old_1450_needle_eligible)
        old_eligible_cnt = sum(old_1450_needle_eligible)
        result = {
            "status": "ok",
            "created_at": _utc_now_iso(),
            "evidence": "retrospective_development_retrieval",
            "max_haystack": max_haystack,
            "folds": fold_meta,
            "use_tier1": tier1,
            "use_cached_traits": False,
            "eligible_catalog_size": len(catalog),
            "excluded_exposed_or_related": len(catalog) - len(unexposed),
            "excluded_duplicate_background": len(unexposed) - len(ungraded_pool),
            "preference_endpoints": len({it.atom_id for it in endpoints}),
            "ungraded_pool_size": len(ungraded_pool),
            "fold_haystack_sizes": fold_sizes,
            "fold_coverage": coverage,
            "n_needles_evaluated": n_needles,
            "fold_needle_counts": fold_needle_counts,
            "old_1450_comparison": {
                "n_needles": n_needles,
                "n_old_1450_eligible": old_eligible_cnt,
                "recall": float(old_eligible_cnt / n_needles) if n_needles else None,
                "drop_rate": (
                    float((n_needles - old_eligible_cnt) / n_needles)
                    if n_needles
                    else None
                ),
            },
            "models": {
                name: _summarize_haystack_ranks(
                    ranks_by_model[name], sizes_by_model[name], last_by_model[name]
                )
                for name, _ in models_to_eval
            },
        }
        if save_to_db:
            _save_run_metadata(conn, "losco_89_great_benchmark", result)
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
