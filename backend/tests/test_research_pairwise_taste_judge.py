"""Invented positions, planted split violations and policy mutations."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import pairwise_taste_judge as j


def profile(k, value, vector=()):
    return j.Profile(
        str(k),
        frozenset({("story", str(k))}),
        ("test", "single"),
        (float(value),),
        float(value),
        vector,
    )


def judge():
    return j.Judge(
        "structure", (8.0,), (-10.0, 0.0, 0.0), 1.0, frozenset(), frozenset()
    )


def page(start):
    return [profile(i + start, float(i != 0)) for i in range(10)]


def test_symmetry_including_no_winner():
    a, b = profile(1, 0), profile(2, 1)
    m = judge()
    assert m.choose(a, b).decision == "b"
    assert m.choose(b, a).decision == "a"
    assert m.choose(a, b).p_a + m.choose(b, a).p_a == 1
    assert m.choose(a, profile(3, 0)).decision == "abstain"
    both = replace(m, both=(4.0, 0.0, 0.0))
    assert both.choose(a, b).decision == both.choose(b, a).decision == "both_dull"
    with pytest.raises(ValueError):
        m.choose(a, replace(b, groups=a.groups))


def test_no_harm_no_mutation_and_no_borrowed_validation():
    cards = page(0)
    before = list(cards)
    m = judge()
    quiet = ("abstain",) * 10

    def mask(proof):
        return j.screen_discover_top10_with_judge(cards, m, validation=proof)

    evidence = []
    for n in range(1, 51):
        v = page(n * 10)
        evidence.append(
            (v, {c.key: "dull" if i == 0 else "great" for i, c in enumerate(v)})
        )
    assert mask(evidence) == ("review",) + quiet[1:]
    whole = [replace(c, stratum=("test", "pair")) for c in cards]
    for changed in (whole, whole[:1] + cards[1:]):
        assert (
            j.screen_discover_top10_with_judge(changed, m, validation=evidence) == quiet
        )
    mismatched = [replace(c, stratum=("test", "pair")) for c in evidence[0][0]]
    assert mask([(mismatched, evidence[0][1]), *evidence[1:]]) == quiet
    assert mask([]) == mask(evidence[:-1]) == quiet
    assert mask(evidence[:1] * 50) == quiet
    assert (
        j.screen_discover_top10_with_judge(
            cards, replace(m, arm="hybrid"), validation=evidence
        )
        == quiet
    )
    evidence[-1][1][evidence[-1][0][0].key] = "great"
    assert mask(evidence) == quiet and cards == before


def test_quarantine_precedes_any_geometry_read():
    class Trap:
        def __contains__(self, key):
            pytest.fail("read denied geometry")

    c = SimpleNamespace(ids=("a",))
    a = SimpleNamespace(linked=True, development=lambda row: False)
    with pytest.raises(ValueError, match="development"):
        j.profile(a, c, Trap())
    a.development = lambda row: True
    a.meta = {"a": {"is_sealed_eval": 1}}
    a.roots = lambda keys: frozenset(keys)
    with pytest.raises(ValueError, match="unsafe"):
        j.profile(a, c, Trap())


def test_selection_fields_have_no_effect():
    e = {"draft_id": "card", "p_market": 0.4, "score": 0.6}
    c = SimpleNamespace(ids=("m",), wave="w6", entry=e, kind="discover", face={})
    a = SimpleNamespace(
        linked=True, development=lambda row: True, meta={}, roots=frozenset
    )
    before = j.profile(a, c, {})
    e.update(is_fresh=True, score=1.0, arm="CONTROL", position=17, grade="drop")
    assert j.profile(a, c, {}) == before and before.anchor is None


def test_fail_before_optimizer_on_component_or_grade_overlap():
    a, b = page(0)[:2]
    with pytest.raises(ValueError, match="component"):
        j.fit([a], [replace(b, groups=a.groups | b.groups)], {})
    with pytest.raises(ValueError, match="grade"):
        j.fit([a], [b], {a.key: "dull", b.key: "great", "extra": "keep"})
    with pytest.raises(ValueError):
        j.Profile("bad", a.groups, a.stratum, (1.0,), vector=(0.5,))


def test_transitive_component_folds_and_held_label_flip():
    pytest.importorskip("numpy")
    cards = [
        profile(i, (i % 3) / 2, ((i % 3) / 2, 1.0) + (0.0,) * 766) for i in range(80)
    ]
    cards[1] = replace(cards[1], groups=cards[1].groups | cards[0].groups)
    cards[2] = replace(cards[2], groups=cards[2].groups | {("story", "1")})
    y = {c.key: ("dull", "keep", "great")[i % 3] for i, c in enumerate(cards)}
    for arm in j.ARMS:
        folds = list(j.crossfit(cards, y, arm=arm))
        assert len(folds) == 5
        assert sorted(sum(int(c.key) < 3 for c in test) for _, _, test, _ in folds) == [
            0,
            0,
            0,
            0,
            3,
        ]
        strict = []
        for f, m, test, roots in folds:
            assert not m.seen & j._groups(test)
            assert roots["0"] == roots["2"]
            for a, b in j.pairs(test):
                assert roots[a.key] != roots[b.key]
                if y[a.key] != y[b.key]:
                    strict.append(
                        (
                            roots[a.key],
                            roots[b.key],
                            m.choose(a, b).p_a,
                            int(j.LEVEL[y[a.key]] > j.LEVEL[y[b.key]]),
                        )
                    )
                    assert (m.choose(a, b).p_a > 0.5) == (
                        j.LEVEL[y[a.key]] > j.LEVEL[y[b.key]]
                    )
        assert j.selective_curve(strict, draws=10)["n"] == 415
        _, model, held, _ = folds[0]
        flipped = {**y, **{c.key: "drop" for c in held}}
        assert next(j.crossfit(cards[::-1], flipped, arm=arm))[1] == model
        with pytest.raises(ValueError):
            model.choose(held[0], next(c for c in cards if c.key in model.keys))


def test_selective_threshold_respects_ties_and_null():
    pytest.importorskip("numpy")
    rows = [(i, 100 + i, 0.9, 1) for i in range(8)] + [
        (8, 108, 0.6, 1),
        (9, 109, 0.6, 0),
        (10, 110, 0.6, 0),
        (11, 111, 0.6, 0),
    ]
    result = j.selective_curve(rows)
    assert result["tau"] == 0.9 and result["coverage"] == pytest.approx(8 / 12)
    assert result == j.selective_curve(rows[::-1])
    assert j.selective_curve([(1, 2, 0.8, 0)])["tau"] is None
    with pytest.raises(ValueError):
        j.selective_curve([(1, 1, 0.8, 1)])


@pytest.mark.parametrize("kind", ["single", "pair"])
def test_cross_kind_bridge_blocks_only_connected_endpoints(kind):
    a, b, c = page(0)[:3]
    a, b, c = (replace(p, stratum=("earlier", kind)) for p in (a, b, c))
    bridge = replace(
        profile(10, 0.5), groups=a.groups | b.groups, stratum=("later", "pair")
    )
    for rows in ([a, b, c, bridge], [bridge, c, b, a]):
        assert {(x.key, y.key) for x, y in j.pairs(rows)} == {
            (a.key, c.key),
            (b.key, c.key),
        }
    assert len(list(j.pairs([a, b, c]))) == 3
