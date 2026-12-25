"""Check the optional-math boundary even when running the full research suite."""

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.research_loop import single_engine
from tools.research_loop.combo_audit import _held_scores
from tools.research_loop.combo_engine import E2_ComboRanker
from tools.research_loop.parallel_neighbors import parallel_neighbors


def test_held_scores_match_centered_ridge_with_and_without_numpy(monkeypatch):
    # Four rows of each class after leaving the first two out. The feature
    # difference d has two generator indicators, one rubric unit and one W1
    # unit. X'X = 2dd', X'y = 2d, so ridge(2) gives d/5 and scores .9, .1.
    rows = [
        {
            "generator": "G1_parallel_family" if positive else "G2_persona_crossroads",
            "feature_dict": {"fam_floor": 4 * positive, "tier2_play": 2},
            "w1_score": 5 * positive,
            "answer": "great" if positive else "keep",
        }
        for positive in (1, 0) * 5
    ]
    assert _held_scores(rows, 0, 1) == pytest.approx((0.9, 0.1), abs=1e-12)
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert _held_scores(rows, 0, 1) == pytest.approx((0.9, 0.1), abs=1e-12)
    assert _held_scores(rows[:7], 0, 1) is None
    with pytest.raises(ValueError, match="invalid combination features"):
        E2_ComboRanker().fit([*rows, dict(rows[0], w1_score=float("nan"))])


def test_backend_neighbor_ties_and_bad_norms(monkeypatch):
    rows = [
        {"atom_id": str(i), "canonical_proposition": "fixture", "_vector": [0, 1]}
        for i in reversed(range(7))
    ]

    def order():
        return [[x["atom_id"] for x in picks] for _, picks in parallel_neighbors(rows)]

    original = order()
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert order() == original
    assert original[0] == list("12345")
    for bad in (0, float("nan"), float("inf")):
        rows[0]["_vector"] = [0, bad]
        with pytest.raises(ValueError, match="Invalid embedding"):
            order()


def test_dense_logistic_fallback_learns_and_preserves_empty_columns(monkeypatch):
    monkeypatch.setattr(single_engine, "_HAS_SCIPY", False)
    rows = [[0, x, 0] for x in (-2, -1, 1, 2)]
    w, bias = single_engine._fit_logistic_sparse_or_dense(rows, [0, 0, 1, 1])
    assert len(w) == 3 and w[0] == w[2] == 0
    a, b, c, d = single_engine._predict_logit(rows, w, bias)
    assert a < b < 0 < c < d
