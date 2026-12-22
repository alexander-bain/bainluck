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


if __name__ == "__main__":
    print("traps and safe neighbors", traps(1000))
    print(json.dumps(rs.grouped_cv(*sample(300)), sort_keys=True))
