"""Deterministic synthetic benchmark. Execute directly for the full scale sweep."""

import math
import random
import sys
import time
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import joint_slate_optimizer as opt
from tools.research_loop import multi_index_retrieval as idx

EMPTY = {"w7": [], "w7b": []}
BAND = idx.learn_band([(i / 100, 0.31 < i / 100 < 0.49) for i in range(101)])


def market(i):
    return idx.Market(str(i), "s" + str(i), "e" + str(i), "p" + str(i), "a", 0.25)


def universe(n, seed=472):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        angle = rng.random() * math.tau
        rows.append(
            replace(
                market(i),
                domain=rng.choice("abc"),
                price=rng.uniform(0.05, 0.95),
                vector=(math.cos(angle), math.sin(angle)),
                predicate=str(rng.randrange(20)),
                geo=str(rng.randrange(70)),
                window=str(rng.randrange(12)),
                yardstick=str(rng.randrange(150)),
            )
        )
    rng.shuffle(rows)
    planted = {}
    traps = set()
    for i in range(n // 200):
        a, b = rows[2 * i : 2 * i + 2]
        tag = "g" + str(i)
        channel = ("entity", "geo_calendar", "predicate", "yardstick", "band")[i % 5]
        a = replace(a, price=rng.uniform(0.1, 0.68), domain="a", predicate="p" + a.key)
        b = replace(
            b,
            price=a.price + rng.uniform(0.09, 0.28),
            domain="b",
            predicate="p" + b.key,
        )
        if channel == "entity":
            b = replace(b, entity=a.entity)
        if channel == "geo_calendar":
            a, b = (replace(x, geo=tag, window="w") for x in (a, b))
        if channel == "predicate":
            a, b = (replace(x, predicate=tag) for x in (a, b))
        if channel == "yardstick":
            a, b = (replace(x, yardstick=tag) for x in (a, b))
        if channel == "band":
            phi = math.atan2(a.vector[1], a.vector[0]) + math.pi * 0.4
            b = replace(b, vector=(math.cos(phi), math.sin(phi)))
        rows[2 * i : 2 * i + 2] = a, b
        planted[tuple(sorted((a.key, b.key)))] = channel
    # Each trap would have a high-recall typed bridge absent the veto.
    for i in range(n // 200):
        j = 2 * (n // 200 + i)
        a, b = rows[j : j + 2]
        a, b = (
            replace(x, yardstick=f"t{i}", price=p) for x, p in ((a, 0.21), (b, 0.42))
        )
        if i % 4 == 0:
            a, b = (replace(x, deadline_family=f"d{i}") for x in (a, b))
        elif i % 4 == 1:
            a, b = (
                replace(a, event="event", side="a"),
                replace(b, event="event", side="b"),
            )
        elif i % 4 == 2:
            b = replace(b, predicate=a.predicate, entity=a.entity)
        else:
            a, b = replace(a, proposition=str(i)), replace(b, implies=(str(i),))
        rows[j : j + 2] = a, b
        traps.add(tuple(sorted((a.key, b.key))))
    # Independent simulated standalone predictions. E1 is never a retrieval input.
    ordinary = {k: rng.uniform(0.01, 0.49) for p in planted for k in p}
    assert max(ordinary.values()) < 0.5
    return rows, planted, traps


def benchmark(n):
    rows, planted, traps = universe(n)
    start = time.perf_counter()
    pop = idx.population(rows, membership=[], offers=EMPTY)
    found = idx.retrieve(pop, band=BAND)
    elapsed = time.perf_counter() - start
    hit = sum(v in found.get(p, ()) for p, v in planted.items())
    assert hit >= 0.98 * len(planted) and not traps.intersection(found)
    print(
        "markets, planted, recalled, traps, leaked, proposed, seconds",
        n,
        len(planted),
        hit,
        len(traps),
        0,
        len(found),
        round(elapsed, 4),
        flush=True,
    )
    return elapsed


def test_indexes_replay_and_veto_mutations():
    assert BAND == (0.3, 0.5)
    rows, planted, traps = universe(1000)

    def run(items):
        return idx.retrieve(
            idx.population(items, membership=[], offers=EMPTY), band=BAND
        )

    found = run(rows)
    assert found == run(reversed(rows))
    assert all(v in found[p] for p, v in planted.items())
    assert not traps.intersection(found)
    cleared = [
        replace(x, deadline_family="", event="", implies=(), entity=x.key) for x in rows
    ]
    assert traps <= run(cleared).keys()
    with pytest.raises(ValueError):
        run([replace(rows[0], vector=(0.0, 0.0))])


def test_closure_and_history():
    a, b, c, d, e = map(market, range(5))
    a = replace(a, secondary=("ent_Link",))
    b = replace(b, secondary=("Link", "second"))
    history = {"w7": ["old"], "w7b": [d.story], "unanswered": [e.story]}
    pop = idx.population(
        [a, b, c, d, e], membership=[("old", ("second",))], offers=history
    )
    assert [k for k in pop.markets if pop.eligible(k)] == [c.key]
    with pytest.raises(ValueError):
        idx.population([a], membership=[], offers={"w7": []})
    with pytest.raises(ValueError):
        idx.population([a], membership=[], offers=history)
    plan = opt.Plan(1, 0, 0, 1, {})
    cards = [
        opt.Card(x.key, "single", (x.key,), "a", 10 - int(x.key))
        for x in (a, b, c, d, e)
    ]
    assert opt.solve(pop, cards, plan).keys == (c.key,)
    with pytest.raises(opt.Infeasible):
        opt.calibrated(pop, cards, plan, [b.key])


def graph(seed, n):
    rng = random.Random(seed)
    pop = idx.population(map(market, range(n)), membership=[], offers=EMPTY)
    cards = []

    def add(kind, members, anchor=""):
        item = opt.Card(
            str(len(cards)),
            kind,
            tuple(map(str, members)),
            rng.choice("abcde"),
            rng.randrange(1, 1000),
            anchor,
        )
        cards.append(item)
        return item

    for i in range(n):
        add("single", [i])
    # Dense: all three arms repeatedly hit a small core. Sparse: broad coverage.
    width = 20 if n == 82 else n
    for _ in range(36):
        a, b, x, y = rng.sample(range(width), 4)
        item = add("pair", [a, b])
        add("control", [x, y], item.key)
    return pop, cards, opt.Plan(3, 2, 1, 1, {"a": 2, "b": 2})


def oracle(pop, cards, plan):
    """Independent integral optimization over a sparse incidence matrix."""
    np = pytest.importorskip("numpy")
    linear = pytest.importorskip("scipy.optimize")
    coo_matrix = pytest.importorskip("scipy.sparse").coo_matrix

    rows = []
    low = []
    high = []

    def limit(ids, l, h):
        rows.append(ids)
        low.append(l)
        high.append(h)

    for t, k in (
        ("single", plan.singles),
        ("pair", plan.pairs),
        ("control", plan.controls),
    ):
        limit({i: 1 for i, c in enumerate(cards) if c.kind == t}, k, k)
    for cat, cap in plan.caps.items():
        limit({i: 1 for i, c in enumerate(cards) if c.category == cat}, 0, cap)
    incidence = {}
    for i, c in enumerate(cards):
        for k in c.members:
            incidence.setdefault(pop.group[k], {})[i] = 1
    for tag in sorted(incidence):
        limit(incidence[tag], 0, 1)
    for i, c in enumerate(cards):
        if c.anchor:
            limit({i: 1, int(c.anchor): -1}, -1, 0)
    for lock in sorted(
        (c for c in cards if c.kind == "single"), key=lambda x: (-x.weight, x.key)
    )[: plan.lock]:
        limit({int(lock.key): 1}, 1, 1)
    x, y, z = zip(*((i, j, v) for i, row in enumerate(rows) for j, v in row.items()))
    A = coo_matrix((z, (x, y)), shape=(len(rows), len(cards))).tocsc()
    result = linear.milp(
        [-c.weight for c in cards],
        integrality=np.ones(len(cards)),
        bounds=linear.Bounds(0, 1),
        constraints=linear.LinearConstraint(A, low, high),
        options={"mip_rel_gap": 0},
    )
    assert result.success and result.mip_gap == 0
    return round(-result.fun)


def check_graphs(reps):
    for n in [82, 250]:
        for i in range(reps):
            pop, cards, plan = graph(i, n)
            best = opt.solve(pop, cards, plan)
            assert best.objective == oracle(pop, cards, plan)
            selected = [cards[int(k)] for k in best.keys]
            assert len({x for c in selected for x in c.members}) == 9
            assert len(selected) == 6 and all(
                c.anchor in best.keys for c in selected if c.anchor
            )
            assert all(
                Counter(c.category for c in selected)[k] <= v
                for k, v in plan.caps.items()
            )
            assert best == opt.solve(pop, reversed(cards), plan)
            targets = [k for k in best.keys] + [
                c.key for c in cards if c.kind == "single" and c.key not in best.keys
            ][:2]
            design = opt.calibrated(pop, cards, plan, targets)
            mass = sum(w for _, w in design.tickets)
            assert all(design.probability(k) > 0 for k in targets)
            assert (
                sum(s.objective * w for s, w in design.tickets) * 100
                >= mass * 99 * best.objective
            )
            assert sum(design.probability(c.key) for c in cards) == 6
        print("stories, exact optima, calibrated designs", n, reps, reps, flush=True)


def test_oracle_and_limit():
    pytest.importorskip("scipy.optimize")
    check_graphs(2)
    with pytest.raises(RuntimeError):
        opt.solve(*graph(1, 82), node_limit=1)


def test_counterexample_and_exact_design():
    pop = idx.population(map(market, range(10)), membership=[], offers=EMPTY)
    cards = [opt.Card(str(i), "single", (str(i),), "a", 10 - i) for i in range(5)]
    cards.extend(
        [
            opt.Card("p", "pair", ("1", "5"), "b", 100),
            opt.Card("q", "pair", ("6", "7"), "b", 30),
            opt.Card("c", "control", ("8", "9"), "b", 9, "p"),
            opt.Card("d", "control", ("8", "9"), "b", 1, "q"),
        ]
    )
    plan = opt.Plan(2, 1, 1, 1, {"b": 2})
    assert opt.solve(pop, cards, plan).keys == ("0", "2", "c", "p")
    dist = opt.calibrated(pop, cards, plan, ["1", "2"])
    assert dist.probability("1") == Fraction(1, 200)
    assert dist.probability("p", "d") == 0
    assert dist.probability("0") == 1
    with pytest.raises(opt.Infeasible):
        opt.solve(pop, cards, replace(plan, caps={"b": 1}))


def test_factual_aliases_and_retired_links():
    a, b = market(0), replace(market(1), price=0.42)
    args = {
        "membership": [("old", ("e2",))],
        "verified_aliases": [("e0", "e1"), ("e1", "e2")],
    }
    pop = idx.population([b, a], offers=EMPTY, **args)
    assert idx.retrieve(pop, band=BAND) == {("0", "1"): ("entity",)}
    prior = idx.population([a, b], offers={"w7": ["old"], "w7b": []}, **args)
    assert not idx.retrieve(prior, band=BAND)
    # Similar spellings alone can quarantine, but cannot create a positive link.
    pop = idx.population([a, replace(b, entity="E-0")], offers=EMPTY, membership=[])
    assert pop.group[a.key] == pop.group[b.key] and not idx.retrieve(pop, band=BAND)


def test_whole_slate_and_forced_rejection():
    pop = idx.population(map(market, range(300)), membership=[], offers=EMPTY)
    cards = [opt.Card(str(i), "single", (str(i),), "s", 300 - i) for i in range(100)]
    for i in range(60):
        cards.append(
            opt.Card(
                f"p{i}", "pair", (str(100 + 2 * i), str(101 + 2 * i)), "p", 300 - i
            )
        )
    for i in range(20):
        cards.append(
            opt.Card(
                f"c{i}",
                "control",
                (str(220 + 2 * i), str(221 + 2 * i)),
                "c",
                300 - i,
                f"p{i}",
            )
        )
    plan = opt.Plan(50, 40, 10, 20, {"s": 50, "p": 40, "c": 10})
    answer = opt.solve(pop, cards, plan)
    assert len(answer.keys) == 100
    assert answer.objective == sum(sum(range(301 - n, 301)) for n in (50, 40, 10))
    rows = list(pop.markets.values())
    rows[101] = replace(rows[101], secondary=("e100",))
    linked = idx.population(rows, membership=[], offers=EMPTY)
    repaired = opt.solve(linked, cards, plan)
    assert "p0" not in repaired.keys and "c0" not in repaired.keys
    assert (
        len(
            {
                linked.group[k]
                for card in cards
                if card.key in repaired.keys
                for k in card.members
            }
        )
        == 150
    )
    with pytest.raises(opt.Infeasible):
        opt.solve(pop, cards, plan, force=[f"c{i}" for i in range(11)])


def stress_band():
    # Deliberately move embedding-only positives off the projection midpoint.
    rows, planted, traps = universe(5000)
    rng = random.Random(49)
    by_key = {m.key: m for m in rows}
    for k, m in by_key.items():
        by_key[k] = replace(m, vector=tuple(rng.gauss(0, 1) for _ in range(16)))
    for (x, y), channel in planted.items():
        if channel != "band":
            continue
        u = by_key[x].vector
        # Orthogonal rotation in independent 2-D planes preserves true distance.
        phi = math.pi * rng.uniform(0.31, 0.49)
        v = []
        for a, b in zip(u[::2], u[1::2]):
            v.extend(
                [
                    a * math.cos(phi) - b * math.sin(phi),
                    a * math.sin(phi) + b * math.cos(phi),
                ]
            )
        by_key[y] = replace(by_key[y], vector=tuple(v))
    # A fixed orthogonal permutation leaves true distances unchanged.
    # Report this sensitivity separately, even if retrieval deteriorates.
    order = rng.sample(range(16), 16)
    for permute in (False, True):
        items = [
            replace(m, vector=tuple(m.vector[i] for i in order)) if permute else m
            for m in by_key.values()
        ]
        pop = idx.population(items, membership=[], offers=EMPTY)
        found = idx.retrieve(pop, band=BAND)
        assert not traps.intersection(found)
        hit = sum(v in found.get(k, ()) for k, v in planted.items())
        if not permute:
            assert hit == len(planted)
        print(
            "off-center, permuted, total and band hits",
            permute,
            hit,
            sum(v == "band" and v in found.get(k, ()) for k, v in planted.items()),
            flush=True,
        )


if __name__ == "__main__":
    for n in [1000, 5000, 10000, 25000]:
        if benchmark(n) >= 5:
            raise RuntimeError("runtime budget missed")
    stress_band()
    check_graphs(505)


@pytest.mark.parametrize("reason", ["w7", "w7b", "uncertain", "excluded", "reserved"])
def test_alias_chain_before_selection(reason):
    from itertools import product

    membership = [("prior", ("X1",)), ("current", ("K3",)), ("fresh", ("Y4",))]
    a = replace(market(1), story="current", entity="K3", yardstick="u")
    b = replace(market(2), story="fresh", entity="Y4", yardstick="u", price=0.44)
    old = replace(market(3), story="prior", entity="X1", reserved=reason == "reserved")
    cards = [opt.Card("model", "pair", (a.key, b.key), "b", 1)]
    plan = opt.Plan(0, 1, 0, 0, {})
    history = {**EMPTY}
    if reason in ("w7", "w7b", "uncertain"):
        history[reason] = ["prior"]
    denied = ["prior"] if reason == "excluded" else []
    for rev, mem, flip, first, last in product((False, True), repeat=5):
        for linked in (True, False):
            edges = [("X1", "M2-A"), ("K3", "M2 A" if linked else "M3 A")]
            if first:
                edges[0] = edges[0][::-1]
            if last:
                edges[1] = edges[1][::-1]
            rows = [a, b, old]
            pop = idx.population(
                rows[::-1] if rev else rows,
                membership=membership[::-1] if mem else membership,
                offers=history,
                excluded=denied,
                verified_aliases=edges[::-1] if flip else edges,
            )
            assert pop.eligible(a.key) != linked
            assert pop.eligible(b.key)
            found = idx.retrieve(pop, band=BAND)
            if linked:
                assert not found
                with pytest.raises(opt.Infeasible):
                    opt.solve(pop, cards, plan)
            else:
                assert found == {("1", "2"): ("yardstick",)}
                assert opt.solve(pop, cards, plan).objective == 1


def test_disjointness_within_and_across_cards():
    a, b, c = map(market, range(3))
    b = replace(b, secondary=(a.entity,))
    pop = idx.population([a, b, c], membership=[], offers=EMPTY)
    pair = opt.Card("p", "pair", (a.key, b.key), "p", 100)
    plan = opt.Plan(0, 1, 0, 0, {})
    with pytest.raises(opt.Infeasible):
        opt.solve(pop, [pair], plan)
    assert opt.solve(
        pop, [pair, replace(pair, key="q", members=(a.key, c.key), weight=1)], plan
    ).keys == ("q",)


def large_conflict(seed):
    rng = random.Random(seed)
    pop = idx.population(
        [replace(market(i), price=0.25 if i % 2 else 0.44) for i in range(250)],
        membership=[],
        offers=EMPTY,
    )
    cards = []

    def add(kind, members, link=""):
        t = opt.Card(
            str(len(cards)),
            kind,
            tuple(map(str, members)),
            rng.choice("abcde"),
            rng.randrange(1, 1000),
            link,
        )
        cards.append(t)
        return t

    for i in range(250):
        add("single", [i])
    for _ in range(180):
        a, b = rng.sample(range(0, 250, 2), 2)
        c, d = rng.sample(range(1, 250, 2), 2)
        p = add("pair", [a, c])
        add("control", [b, d], p.key)
    return pop, cards, opt.Plan(50, 40, 10, 20, dict.fromkeys("abcde", 25))


def test_large_branch_bound_conflicts():
    pytest.importorskip("scipy.optimize")
    pop, cards, plan = large_conflict(472)
    answer = opt.solve(pop, cards, plan)
    assert answer.objective == oracle(pop, cards, plan)
    assert len(answer.keys) == 100
    assert (
        len({pop.group[k] for c in cards if c.key in answer.keys for k in c.members})
        == 150
    )
    assert answer == opt.solve(pop, reversed(cards), plan)
