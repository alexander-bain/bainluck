"""Counterfactual leakage checks for the nested standalone ranking stack."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.research_loop import single_engine as engine


def _item(i: int) -> engine.MarketItem:
    title = f"Fixture event number {i}"
    return engine.MarketItem(
        atom_id=f"atom-{i}",
        story_cluster_id=f"story-{i}",
        cv_fold=i % 5,
        raw_title=title,
        canonical_proposition=title,
        p_market=(i + 1) / 60,
        canonical_grade=("dull", "keep", "great")[i % 3] if i < 30 else None,
        ordinal_target=i % 3 if i < 30 else None,
    )


def _pairs() -> list[engine.PairwisePair]:
    return [
        engine.PairwisePair(f"pref-{i}", _item(i), _item(i + 1))
        for i in range(30, 50, 2)
    ]


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[engine.MarketItem]:
    # Hold grouping and semantic features constant. Exercise the real B2
    # optimizers, nested refits, feature scaling, both heads and calibration.
    def vectors(self, items, folds=None):
        return [0.0] * len(items), [0.0] * len(items), [[] for _ in items]

    def fixed(items, n_folds=5):
        assert n_folds == 5
        return [it.cv_fold for it in items]

    monkeypatch.setattr(engine, "_make_group_folds", fixed)
    monkeypatch.setattr(engine.E1_SingleStack, "_fit_semantic_representation", vectors)
    monkeypatch.setattr(engine.E1_SingleStack, "_transform_semantic", vectors)
    return [_item(i) for i in range(30)]


def test_own_grade_cannot_move_the_input_to_great_calibration(rows, monkeypatch):
    original = engine._fit_platt_scaling
    inputs = []

    def observe(logits, labels):
        inputs.append((tuple(logits), tuple(labels)))
        return original(logits, labels)

    monkeypatch.setattr(engine, "_fit_platt_scaling", observe)

    def calibration(data):
        inputs.clear()
        engine.E1_SingleStack(use_b2_stack=True).fit(data)
        assert [len(labels) for _, labels in inputs] == [30, 20]
        return inputs[1]

    order = sorted(
        (i for i, it in enumerate(rows) if it.ordinal_target in (1, 2)),
        key=lambda i: rows[i].cv_fold,
    )
    logits, labels = calibration(rows)
    assert labels == tuple(int(rows[i].canonical_grade == "great") for i in order)
    assert len(set(logits)) > 1
    for slot, i in enumerate(order):
        new = 3 - rows[i].ordinal_target
        changed = list(rows)
        changed[i] = replace(
            rows[i], ordinal_target=new, canonical_grade="great" if new == 2 else "keep"
        )
        updated, targets = calibration(changed)
        assert targets[slot] != labels[slot]
        assert updated[slot] == pytest.approx(logits[slot], abs=1e-10, rel=0)
        # Positive control: a changed training label does affect other folds.
        assert any(abs(a - b) > 1e-7 for a, b in zip(logits, updated))


def test_pair_only_endpoints_exclude_their_own_preference(rows, monkeypatch):
    pairs = _pairs()
    original = engine.E1_SingleStack._build_feature_row
    captured = {}

    def observe(self, item, *args, **kwargs):
        features = original(self, item, *args, **kwargs)
        if item.ordinal_target is None:
            captured[item.atom_id] = tuple(
                features[self.feature_names.index(name)]
                for name in ("oof_b2_great_logit", "oof_b2_playable_logit")
            )
        return features

    monkeypatch.setattr(engine.E1_SingleStack, "_build_feature_row", observe)

    def endpoint_logits(preferences):
        captured.clear()
        engine.E1_SingleStack(calibrate=False).fit(rows, preferences)
        assert len(captured) == 20
        return captured.copy()

    baseline = endpoint_logits(pairs)
    assert len(set(baseline.values())) > 1
    for index, pair in enumerate(pairs):
        flipped = list(pairs)
        flipped[index] = replace(pair, winner=pair.loser, loser=pair.winner)
        alternate = endpoint_logits(flipped)
        for endpoint in (pair.winner, pair.loser):
            key = endpoint.atom_id
            assert alternate[key] == pytest.approx(baseline[key], abs=1e-10, rel=0)
        assert any(abs(alternate[k][0] - v[0]) > 1e-7 for k, v in baseline.items())


def test_pairwise_ablation_excludes_preferences_in_every_b2_fit(rows, monkeypatch):
    original = engine.B2_FunRank_Hashed.fit
    sizes = []

    def observe(self, train_items, pairwise_pairs=None):
        assert not pairwise_pairs
        assert all(it.ordinal_target is not None for it in train_items)
        sizes.append(len(train_items))
        return original(self, train_items, pairwise_pairs)

    monkeypatch.setattr(engine.B2_FunRank_Hashed, "fit", observe)
    model = engine.E1_SingleStack(use_pairwise=False).fit(rows, _pairs())
    assert set(model._b2_oof) == {it.atom_id for it in rows}
    assert {18, 24, 30}.issubset(sizes)
