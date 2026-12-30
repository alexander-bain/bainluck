import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import hinged_arena_trial as h


def pool(n=200):
    items = [
        h.Candidate(str(i), f"x{i}", f"y{i}", f"z{i}", 0.0, ((i + 1) / n,))
        for i in range(n)
    ]
    return items, {k: k for c in items for k in (c.anchor, c.structural, c.baseline)}


def test_compiler():
    pytest.importorskip("numpy")
    items, g = pool()
    a = h.compile_duels(items, g, set(), seed=472)
    assert a == h.compile_duels(items[::-1], g, set(), seed=472)
    blind, key = a
    assert len(blind) == len(key) == 50
    assert {int(r[0]) for r in key.values()} == set(range(150, 200))
    for code, left, right in blind:
        assert left[0] == right[0] and left != right
        assert (left, right)[key[code][1]][1] == items[int(key[code][0])].structural
    assert h.design_efficiency(items, g, seed=472)["ratio"] > 3


def test_standalone_and_veto():
    pytest.importorskip("numpy")
    items, g = pool(2)
    row = h.Candidate("c", "x0", "y0", None, 0.0, (1.0,))
    decks, _ = h.compile_duels([row], g, set(), n=1, seed=12)
    assert sorted(map(len, decks[0][1:])) == [1, 2]
    for group in (g, g | {"x0": "y0"}):
        with pytest.raises(ValueError):
            h.compile_duels(items, group, {"z1"}, seed=1, n=2)
    with pytest.raises(ValueError):
        h.compile_duels(items, g | {"x0": "x1"}, set(), seed=1, n=2)


def test_exact_calibration_against_enumeration():
    assert h.exact_cluster_p([2, 2, -2, 0]) == 0.5
    for rho in (0.0, 0.35, 1.0):
        for p in (0.5, 0.6):
            rate = 0.0
            for margins in itertools.product((-2, 0, 2), repeat=5):
                mass = 1.0
                for v in margins:
                    q = p if v > 0 else 1 - p
                    mass *= (
                        q * q + rho * q * (1 - q) if v else 2 * (1 - rho) * p * (1 - p)
                    )
                rate += mass * (h.exact_cluster_p(margins) <= 0.05)
            assert rate == pytest.approx(h.correlated(10, p, rho)["power"])
    assert h.iid(50, 0.60)["randomized_bound"] < 0.41
    assert h.iid(179, 0.60)["power"] > 0.85


def test_simulated_size_and_information():
    r = h.simulation(replicates=3000)
    assert r["designed_vs_random"] > 3
    assert r["hinge_only_same_contrast"] < 3
    for k in ("size", "power"):
        assert abs(r["simulated"][k] - r["exact"][k]) < 0.025
    assert r["exact"]["size"] <= 0.05
    assert r["exact"]["power"] < 0.30


def test_exact_repair_when_top_contrast_blocks_two_comparisons():
    pytest.importorskip("numpy")
    pytest.importorskip("scipy.optimize")
    examples = [
        h.Candidate(k, k[0], k[1], None, 0.0, (v,))
        for k, v in [("ab", 1.0), ("ac", 0.7), ("bd", 0.7)]
    ]
    g = {s: s for s in "abcd"}
    design = h.compile_duels(examples, g, set(), seed=1, n=2)
    assert design == h.compile_duels(examples[::-1], g, set(), seed=1, n=2)
    assert {k[0] for k in design[1].values()} == {"ac", "bd"}
    with pytest.raises(ValueError):
        h.compile_duels(examples, g, {"d"}, seed=1, n=2)
