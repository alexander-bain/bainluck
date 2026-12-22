"""Synthetic cases only. Run this file as a module for the aggregate stress report."""

import itertools
import json
import math
import random
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import residual_synergy as rs


def sample(n=150, seed=472):
    rng = random.Random(seed)
    cases = []
    for i in range(n):

        def leg(j):
            return rs.Leg(
                str(j),
                f"s{j}",
                f"e{j}",
                "exit",
                "a",
                rng.random() * 0.68,
                rng.uniform(0.05, 0.95),
                rng.random(),
                age=rng.random(),
            )

        a, b = leg(2 * i), leg(2 * i + 1)
        kind = rng.randrange(4)
        b = replace(
            b,
            domain="b",
            predicate="award" if kind != 1 else "default",
            entity=a.entity if kind < 2 else b.entity,
        )
        if kind == 2:
            a = replace(a, bridges=("place",))
            b = replace(b, bridges=a.bridges)
        d = rng.random()
        # Independent data generator. No call to design() for the outcome.
        score = (
            -2.4
            + 2 * max(a.e1, b.e1)
            + [2.6, -1.3, 1.9 * math.sin(math.pi * d), 0][kind]
        )
        cases.append(
            rs.Judgment(
                rs.Pair(a, b, d), rng.random() < 1 / (1 + math.exp(-score)), "synthetic"
            )
        )
    return cases, [x for r in cases for x in (r.pair.a, r.pair.b)]


def traps(n):
    tp = tn = 0
    for i in range(n):
        a, b = sample(1, i)[1]
        a = replace(a, proposition="a", event="e", side="left", deadline_family="p")
        b = replace(b, entity="peer", predicate=a.predicate)
        for bad, good in [
            (replace(b, deadline_family="p"), replace(b, deadline_family="q")),
            (replace(b, implies=("a",)), replace(b, implies=("c",))),
            (replace(b, event="e", side="right"), replace(b, event="f", side="right")),
            (
                replace(b, entity=a.entity),
                replace(b, entity=a.entity, predicate_scope="other"),
            ),
            (replace(b, proposition="a"), replace(b, proposition="b")),
        ]:
            for op in (lambda p, q: (p, q), lambda p, q: (q, p)):
                tp += bool(rs.veto(*op(a, bad)))
                tn += not rs.veto(*op(a, good))
    return tp, tn


def test_traps_and_mutated_proofs():
    assert traps(100) == (1000, 1000)
    a, b = sample(1)[1]
    b = replace(b, entity=a.entity, predicate="award", domain=a.domain, bridges=())
    p = rs.Pair(a, b, 0.5)
    assert rs.design(p) == rs.design(rs.Pair(b, a, 0.5))
    assert rs.design(p)[1][:3] == (1, 0, 0.0)
    b = replace(b, entity="other", domain="b")
    assert rs.design(rs.Pair(a, b, 0.5))[1][2] == 0
    a, b = [replace(x, bridges=("place",)) for x in (a, b)]
    assert [rs.design(rs.Pair(a, b, d))[1][2] for d in (0, 0.5, 1)] == [0, 1, 0]

    def tension(x, y):
        return rs.design(
            rs.Pair(replace(a, probability=x), replace(b, probability=y), 0.2)
        )[1][3]

    assert tension(0.55, 0.4) > tension(0.95, 0.15)
    with pytest.raises(ValueError):
        rs.design(replace(p, distance=float("nan")))


def test_exposure_closure_and_label_mutations():
    rows, cat = sample(40)
    cat.append(replace(cat[0], key="extra", entity_aliases=(cat[3].entity,)))
    groups, folds = rs.partition(rows, cat)
    assert groups[0] == groups[1] and folds[0] == folds[1]
    assert set(folds) == set(range(5))
    assert rs.partition([replace(r, great=not r.great) for r in rows], cat) == (
        groups,
        folds,
    )
    for bad in (replace(rows[0], great="keep"), replace(rows[0], audience="second")):
        with pytest.raises(ValueError):
            rs.partition([bad, *rows[1:]], cat)
    with pytest.raises(ValueError):
        rs.partition([*rows, rows[0]], cat)
    with pytest.raises(ValueError):
        rs.partition(rows, cat[:-1] + [replace(cat[-1], reserved=True)])


def test_permutation_brute_force_and_auc_ties():
    y = [1, 0, 0, 1, 1, 0]
    w = [-2, 3, 1, 2, 4, 2]
    pairs = [([0], [1]), ([2], [3]), ([4], [5])]

    def statistic(t):
        return sum(w[i] * t[i] for i in range(6))

    all_stats = [
        statistic(sum(order, ()))
        for order in itertools.product(((0, 1), (1, 0)), repeat=3)
    ]
    center = sum(all_stats) / len(all_stats)
    expected = sum(
        abs(s - center) >= abs(statistic(y) - center) for s in all_stats
    ) / len(all_stats)
    assert rs.exact_swaps(w, y, pairs) == expected
    assert rs._metrics(y, [1] * 6, list(range(6)), 2) == (0.5, 1)
    assert rs._metrics([1], [0.5], [0], 2) == (None, None)


def test_cross_fit_proxy_rejection_and_replay():
    np = pytest.importorskip("numpy")
    rng = np.random.default_rng(472)
    x = np.column_stack([np.ones(128), rng.random((128, 4))])
    y = rng.integers(0, 2, 128)
    assert list(rs.partial_gate(x, y, np.column_stack((x, y)))[0]) == [False] * 5 + [
        True
    ]
    rows, cat = sample()
    report = rs.grouped_cv(rows, cat, draws=100, ablate=False)
    assert report == rs.grouped_cv(
        reversed(rows), reversed(cat), draws=100, ablate=False
    )
    assert report["full"]["overall"]["auc"]["delta"] > 0
    assert report["full"]["ordinary"]["auc"]["delta"] > 0
    assert (
        rs.fit(rows, ()).scores(rows[0].pair)[0] == rs.fit(rows).scores(rows[0].pair)[0]
    )


def test_offsets_cannot_move_cards_between_folds():
    rows, _ = sample(20)
    rows = [replace(r, great=(i % 4 == 0)) for i, r in enumerate(rows)]
    folds = [i // 4 for i in range(20)]
    base = [float(i % 4) for i in range(20)]
    shifted = [x + 100 * f for x, f in zip(base, folds)]
    y = [r.great for r in rows]
    keys = [r.pair.key for r in rows]
    # A pooled AUC spuriously rewards pure fold offsets.
    assert rs._metrics(y, shifted, keys, 2)[0] > rs._metrics(y, base, keys, 2)[0]
    scores = (base, shifted)
    out = rs.inference(rows, list(range(20)), folds, scores, 2, 100, 472)
    assert out["auc"]["delta"] == out["great_at_2"]["delta"] == 0
    assert out["auc"]["anchor"] == 0
    assert out["auc"]["ci95"] in (None, [0, 0])
    assert out["auc"]["p"] == 1


def test_unequal_fold_comparisons_and_stratified_swaps():
    rows, _ = sample(30)
    rows.sort(key=lambda r: r.pair.key)
    folds = [i // 6 for i in range(30)]
    # Two matched groups of three per fold. All have the same stratum profile.
    rows = [
        replace(
            r,
            great=i % 6 <= folds[i] % 3,
            pair=replace(r.pair, a=replace(r.pair.a, e1=0.8)),
        )
        for i, r in enumerate(rows)
    ]
    groups = [i // 3 for i in range(30)]
    a = [i % 3 for i in range(30)]
    b = [(i * 7) % 11 for i in range(30)]
    out = rs.inference(rows, groups, folds, (a, b), 3, 100, 12)
    y = [r.great for r in rows]

    def direct(scores, labels):
        rates = []
        total = comparisons = hits = 0
        for fold in range(5):
            ids = [i for i in range(len(rows)) if folds[i] == fold]
            comparisons_here = [
                int(scores[i] > scores[j]) + 0.5 * int(scores[i] == scores[j])
                for i in ids
                if labels[i]
                for j in ids
                if not labels[j]
            ]
            total += sum(comparisons_here)
            comparisons += len(comparisons_here)
            rates.append(sum(comparisons_here) / len(comparisons_here))
            ids.sort(key=lambda i: (-scores[i], rows[i].pair.key))
            hits += sum(labels[i] for i in ids[:3])
        return total / comparisons, sum(rates) / 5, hits / 5

    observed = [direct(v, y) for v in (a, b)]
    assert observed[0][0] != observed[0][1]
    for idx, key in enumerate(("anchor", "residual")):
        assert out["auc"][key] == pytest.approx(observed[idx][0])
        assert out["auc"]["equal_fold_mean"][key] == pytest.approx(observed[idx][1])
        assert out["great_at_3"][key] == pytest.approx(observed[idx][2])
    assert out["swaps"] == 5
    for endpoint, column in (("auc", 0), ("great_at_3", 2)):
        deltas = []
        for flags in itertools.product((False, True), repeat=5):
            permuted = list(y)
            for f, flip in enumerate(flags):
                if flip:
                    u = 6 * f
                    permuted[u : u + 6] = y[u + 3 : u + 6] + y[u : u + 3]
            deltas.append(direct(b, permuted)[column] - direct(a, permuted)[column])
        center = sum(deltas) / len(deltas)
        p = sum(abs(d - center) + 1e-10 >= abs(deltas[0] - center) for d in deltas) / 32
        assert out[endpoint]["p"] == p


def test_missing_fold_support_is_explicit():
    rows, _ = sample(50)
    rows = [replace(r, great=bool(i % 2 and i >= 10)) for i, r in enumerate(rows)]
    folds = [i // 10 for i in range(50)]
    score = list(range(50))

    def check(last):
        return rs.inference(
            rows[:last],
            score[:last],
            folds[:last],
            (score[:last], score[:last]),
            10,
            100,
            472,
        )

    full = check(50)
    assert full["auc"] is None and full["auc_folds"] == 4
    assert full["great_at_10"]["residual"] == 4
    short = check(49)
    assert short["great_at_10"] is None and short["top_k_folds"] == 4
    assert check(40)["great_at_10"] is None
    assert check(0)["auc"] is None
    with pytest.raises(ValueError):
        rs.inference(rows, [0] * 50, folds, (score, score), 10, 100, 472)


def test_ordinary_cluster_support_controls_bootstrap():
    pytest.importorskip("numpy")
    original, _ = sample(300, 472)
    for count in (5, 9, 10):
        rows = []
        j = 0
        for row in original:
            a, b = row.pair.a, row.pair.b
            if max(a.e1, b.e1) < 0.5:
                a = replace(a, story=f"shared-{j % count}")
                row = replace(row, pair=replace(row.pair, a=a))
                j += 1
            rows.append(row)
        cat = [leg for row in rows for leg in (row.pair.a, row.pair.b)]
        result = rs.grouped_cv(rows, cat, draws=100, ablate=False)["full"]["ordinary"]
        assert result["n"] == 167 and result["clusters"] == count
        if count == 5:
            assert result["auc"]["delta"] == pytest.approx(0.39934, abs=0.00001)
            assert result["great_at_10"]["delta"] == pytest.approx(4.4)
        metrics = (
            result["auc"],
            result["auc"]["equal_fold_mean"],
            result["great_at_10"],
        )
        for metric in metrics:
            if count < 10:
                assert metric["ci95"] is None and metric["valid_draws"] == 0
            else:
                assert metric["ci95"][0] < metric["ci95"][1]
        assert sum(result["clusters_per_fold"]) == count
        assert min(result["clusters_per_fold"]) == count // 5


def shuffled_catalogs():
    """Replay the shuffled bridge control. Pooling here is the negative control."""
    pooled, weighted, equal = [], [], []
    for seed in range(472, 572):
        cases, catalog = sample(4000, seed)
        _, root = rs.components(catalog)
        eligible = []
        for row in cases:
            a, b = row.pair.a, row.pair.b
            if (
                root[a.key] != root[b.key]
                and 0.08 <= abs(a.probability - b.probability) <= 0.30
                and set(a.bridges).intersection(b.bridges)
            ):
                eligible.append(row)
        labels = [r.great for r in eligible]
        random.Random(seed).shuffle(labels)
        rows = sorted(
            (replace(r, great=y) for r, y in zip(eligible, labels, strict=True)),
            key=lambda r: r.pair.key,
        )
        _, folds = rs.partition(rows, catalog)
        cells = [[i for i, f in enumerate(folds) if f == k] for k in range(5)]
        scores = [None] * len(rows)
        for k, ids in enumerate(cells):
            model = rs.fit([r for i, r in enumerate(rows) if folds[i] != k])
            for i in ids:
                scores[i] = model.scores(rows[i].pair)
        keys = [r.pair.key for r in rows]
        y = [r.great for r in rows]
        rankings = tuple(zip(*scores))
        pooled.append([rs._metrics(y, s, keys, 20)[0] for s in rankings])
        metrics = [rs._within_folds(cells, y, s, keys, 20) for s in rankings]
        weighted.append([m[0] for m in metrics])
        equal.append([m[2] for m in metrics])
    for method, matrix in (
        ("pooled", pooled),
        ("comparisons", weighted),
        ("equal", equal),
    ):
        a, b = (math.fsum(col) / len(col) for col in zip(*matrix))
        print("shuffled", method, a, b, b - a)
        if method != "pooled":
            assert abs(b - a) < 0.002


if __name__ == "__main__":
    print("traps and safe neighbors", traps(1000))
    print(json.dumps(rs.grouped_cv(*sample(300)), sort_keys=True))
    shuffled_catalogs()
