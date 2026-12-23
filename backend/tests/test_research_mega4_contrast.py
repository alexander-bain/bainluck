import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import contrastive_synergy as cs


def test_ten_thousand_traps_and_ten_thousand_near_misses():
    traps = clean = 0
    for i in range(10_000):
        ref = cs.Condition(str(i), "Advance", "Season")
        other = replace(ref, predicate=" ADVANCE ", scope="season")
        d = date(2020, 1, 1) + timedelta(i % 270)
        gap = timedelta(days=i % 90 + 1)
        if i % 4 == 0:
            a, b = replace(ref, deadline=d), replace(other, deadline=d + gap)
            safe = replace(b, scope="later season")
        elif i % 4 == 1:
            a = replace(
                ref,
                threshold=i,
                unit="length",
                direction="above" if i % 8 == 1 else "below",
            )
            b = replace(a, threshold=i + 1)
            safe = replace(b, subject=str(i + 1))
        elif i % 4 == 2:
            a, b = (
                replace(ref, round_index=i % 5),
                replace(other, round_index=i % 5 + 1),
            )
            safe = replace(b, scope="separate tournament")
        else:
            a = replace(
                ref, deadline=d, threshold=i + 1, unit="amount", direction="above"
            )
            b = replace(a, deadline=d + gap, threshold=i)
            safe = replace(b, threshold=i + 2)
        traps += int(cs.trap(a, b) and cs.trap(b, a))
        clean += int(not cs.trap(a, safe) and not cs.trap(safe, a))
    assert (traps, clean) == (10000, 10000)


def test_invalid_geometry_and_opposition():
    c = cs.Condition("s", "p", "t", direction="above", unit="a", threshold=3)
    assert cs.trap(c, replace(c, direction="below"))
    for change in ({"scope": ""}, {"threshold": float("nan")}, {"round_index": True}):
        with pytest.raises(ValueError):
            cs.trap(c, replace(c, **change))


def test_parameter_direction_in_planted_bilinear_design():
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    rng = np.random.default_rng(472)
    v = rng.normal(size=(800, 2, 4))
    rows = [((0.35, 0.4), (0.6, 0.4), x) for x in v]
    x = cs.bilinear(rows)[:, :4]
    assert np.allclose(x, cs.bilinear([(s, p, v[::-1]) for s, p, v in rows])[:, :4])
    beta = np.array([1.7, -1.2, 0, 0.55])
    y = (x @ beta + rng.logistic(size=len(x)) > 0).astype(int)
    fit = cs.coefficients(x, y, list(range(len(x))), penalty=0.01)
    assert (fit @ beta) / (np.linalg.norm(fit) * np.linalg.norm(beta)) > 0.98
    assert np.allclose(cs.coefficients(x, y, [0] * len(y)), 0)


def test_zero_shrinkage_no_inner_evidence():
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    v = np.eye(2)
    rows = [((0.5, 0.2), (0.2, 0.4), v)] * 18
    test = rows[:1] + [((0.7, 0.6), (0.6, 0.4), (None, v[0]))]
    assert cs.predict(rows, np.arange(18) % 2, list(range(18)), test).tolist() == [
        0.5,
        0.7,
    ]
    assert cs.predict(rows, [0] * 18, list(range(18)), test).tolist() == [0.5, 0.7]


def test_between_wave_prevalence_cannot_pass_the_guard():
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    waves = [i // 30 for i in range(60)]
    labels = [int(i % 3 <= w) for i, w in enumerate(waves)]
    vectors = [np.array([[1.0, 0.0], [float(w), 1.0 - w]]) for w in waves]
    rows = [((0.4, 0.25), (0.3, 0.42), v) for v in vectors]
    g = list(range(len(rows)))
    assert np.allclose(cs.predict(rows, labels, g, rows, strata=waves), 0.4)
    assert np.allclose(cs.coefficients(cs.bilinear(rows), labels, g, strata=waves), 0.0)
    with pytest.raises(ValueError):
        cs.predict(rows, labels, g, rows, strata=waves[:-1])
