"""Planted ordered utility, boundary checks and paired comparison accounting."""

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.research_loop import joint_human_ranker as rank


def item(values, k):
    return rank.Item(tuple(values), frozenset({("s", str(k))}))


def test_recovery():
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy.optimize")
    rng = np.random.default_rng(472)
    beta = np.array([1.0, -0.65, 0.35])
    samples = rng.normal(size=(6000, 3))
    signals = samples @ beta
    items = [item(x, i) for i, x in enumerate(samples)]
    z = signals[:2000] + rng.logistic(size=2000)
    grades = [
        (items[i], "great" if v > 1 else "dull" if v < -0.45 else "keep")
        for i, v in enumerate(z)
    ]
    duels = [
        rank.Duel(
            items[i],
            items[i + 1],
            "a_better"
            if signals[i] - signals[i + 1] + rng.logistic() > 0
            else "b_better",
        )
        for i in range(2000, 6000, 2)
    ]
    fitted = rank.fit(grades, duels)
    assert fitted.beta == pytest.approx(beta, abs=0.1)
    assert fitted.intercept == pytest.approx(-1.0, abs=0.15)
    assert fitted.gap == pytest.approx(1.45, abs=0.15)
    assert fitted.great(replace(items[0], veto=True)) == 0


def test_reversed_comparisons_joint_verdicts_and_traps():
    pytest.importorskip("scipy.optimize")
    a, b = item([1], 1), item([-1], 2)
    c, d = item([0.6], 3), item([-0.6], 4)
    grades = [(a, "keep"), (b, "keep")]
    prefer = rank.Duel(a, b, "a_better")
    turns = [prefer, rank.Duel(a, c, "both_great"), rank.Duel(b, d, "both_dull")]
    fitted = rank.fit(grades, turns)
    assert fitted.beta[0] > rank.fit(grades, [prefer]).beta[0] > 0
    assert rank.fit(grades, [rank.Duel(b, a, "b_better"), *turns[1:]]) == fitted
    assert (
        rank.fit(
            grades,
            [
                *turns,
                rank.Duel(b, a, "a_better", True),
                rank.Duel(replace(b, veto=True), a, "a_better"),
            ],
        )
        == fitted
    )
    assert rank.fit(grades + [(a, "fix"), (a, "drop")], turns).great(a) < fitted.great(
        a
    )
    with pytest.raises(ValueError, match="held"):
        rank.fit(grades, turns, held=d.groups)
    with pytest.raises(ValueError, match="unknown"):
        rank.fit(grades, [rank.Duel(a, b, "tie")])


def test_transitive_partition():
    rows = [item([1], j) for j in range(8)]
    rows.append(replace(rows[0], groups=rows[0].groups | rows[2].groups))
    rows.append(replace(rows[1], groups=rows[1].groups | rows[2].groups))
    folds, _ = rank.split(rows)
    assert len(set(folds)) == 5 and folds[0] == folds[1] == folds[2] == folds[-1]
    assert rank.split(rows[::-1])[0][::-1] == folds
    with pytest.raises(ValueError):
        rank.split(rows[:4])


def test_auc_cannot_compare_different_fits_or_waves():
    pytest.importorskip("numpy")
    rows = [
        SimpleNamespace(wave=w, answer=g)
        for w, g in [(1, "great"), (1, "keep"), (2, "dull"), (1, "dull")]
    ]
    scores = [
        {k: v for k in ("max_e1", "residual_tension", "ordinal")} for v in (0, 0, 1, 1)
    ]
    data = rank.metrics(list(range(4)), rows, scores, [0, 0, 0, 1], list(range(4)), 200)
    assert data["comparisons"] == 1 and data["ordinal"]["auc"] == 0.5
    assert data["ordinal"]["pooled_oof_auc"] == pytest.approx(1 / 6)
    assert "pooled_oof_20" not in data["ordinal"]
    assert rank.metrics([], rows, scores, [], [], 100)["ordinal"]["auc"] is None


def test_require_linkage():
    with pytest.raises(ValueError, match="audience"):
        rank.benchmark(SimpleNamespace(linked=False))


def test_final_wave_withholds_other_cards_and_shared_training_legs():
    pytest.importorskip("scipy.optimize")
    from tools.research_loop.real_wave_adapter import Archive, Card, Closure

    a = Archive.__new__(Archive)
    a.cards = []
    a.linked = True
    a.arena = []
    a.atoms = {}
    a.groups = Closure()
    a.reserved = set()
    a.screen = {}
    for wave in ("w4", "w9"):
        for i in range(25):
            key = f"{wave}-{i}"
            ids = [key + "a", key + "b"]
            p = 0.1 + i * 0.02
            if wave == "w9":
                a.screen.update({k: {"e1_v9": p} for k in ids})
            entry = {
                "draft_id": key,
                "atom_ids": ids,
                "probabilities": [0.2, 0.4],
                "e2_v3_p_great": p,
                "e2_v8_p_great": p,
                "member_e1_v4": [p, p],
            }
            a.cards.append(
                Card(wave, "combos", entry, {}, "great" if i % 2 else "keep")
            )
    a.cards.extend(
        [
            Card("w4", "singles", {"atom_id": "w9-1a"}, {}, "dull"),
            Card("w9", "singles", {"atom_id": "unused"}, {}, "great"),
        ]
    )
    before = "2020-01-01T00:00:00Z"
    freeze = "2020-01-02T00:00:00Z"
    after = "2020-01-03T00:00:00Z"
    assert rank.benchmark(a, time_ordered=True)["missing_cutoff"]
    for c in a.cards:
        if c.wave == "w9":
            c.forecast = {"frozen_at": freeze}
    assert rank.benchmark(a, time_ordered=True)["eligible_training_pairs"] == 0
    for c in a.cards:
        if c.wave == "w4":
            c.graded_at = before
    result = rank.benchmark(a, time_ordered=True, draws=32)
    assert result["training"] == [
        {
            "held": 25,
            "ordinal": 25,
            "residual": 25,
            "ordinal_duels": 0,
            "ordinal_arena_duels": 0,
        }
    ]
    assert "unresolved_sensitivity" not in result["all"]
    assert result["all"]["ordinal_arena"]["vs_ordinal"]["delta_auc"] == 0

    a.atoms = {
        "a": {"market_id": 1, "raw_title": "A"},
        "b": {"market_id": 2, "raw_title": "B"},
    }
    t = {
        "is_check": False,
        "revised": False,
        "issue_tags": [],
        "card_a_id": 1,
        "card_b_id": 2,
        "card_a_title": "A",
        "card_b_title": "B",
        "verdict": "a_better",
    }
    for resolved in (True, False):
        if not resolved:
            a.atoms.pop("b")
        for stamp, n in (
            (before, 1),
            (freeze, 0),
            (after, 0),
            (None, 0),
            ("2020-01-01", 0),
            ("2020-01-01T19:00:00-05:00", 0),
        ):
            a.arena = [dict(t, graded_at=stamp)]
            a.cards[0].graded_at = stamp
            report = rank.benchmark(a, time_ordered=True, draws=32, exploratory=True)
            used = report["training"][0]
            assert used["ordinal_arena_duels"] == int(resolved) * n
            assert used["unresolved_sensitivity_duels"] == n
            assert used["residual"] == used["ordinal"] == 24 + n
