"""Exact offline packing and an explicit, finite randomized evaluation design.

Weights are nonnegative fixed-point integers. Matched control links must come
from the frozen leg matcher, after the caller's reader and source checks. This
module never relaxes quotas, fabricates links or silently returns a heuristic.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from .multi_index_retrieval import Population, redundant


@dataclass(frozen=True)
class Card:
    key: str
    kind: str
    members: tuple[str, ...]
    category: str
    weight: int
    anchor: str = ""


@dataclass(frozen=True)
class Plan:
    singles: int
    pairs: int
    controls: int
    lock: int
    caps: dict[str, int]


@dataclass(frozen=True)
class Slate:
    objective: int
    keys: tuple[str, ...]


class Infeasible(ValueError):
    """No completion for these exact quotas."""


def _prepare(pop: Population, cards, plan):
    quota = {"single": plan.singles, "pair": plan.pairs, "control": plan.controls}
    if (
        any(
            type(v) is not int or v < 0
            for v in (*quota.values(), plan.lock, *plan.caps.values())
        )
        or plan.controls > plan.pairs
        or plan.lock > plan.singles
    ):
        raise ValueError("inconsistent plan")
    taken = set()
    groups = {}
    by_key = {}
    for c in cards:
        if (
            not c.key
            or c.key in taken
            or c.kind not in quota
            or not c.category
            or type(c.weight) is not int
            or c.weight < 0
            or (c.kind == "control") != bool(c.anchor)
            or len(c.members) != (1 if c.kind == "single" else 2)
            or not all(k in pop.markets for k in c.members)
        ):
            raise ValueError("invalid card")
        taken.add(c.key)
        if not all(pop.eligible(k) for k in c.members):
            continue
        if len(c.members) == 2 and redundant(*(pop.markets[k] for k in c.members)):
            continue
        # Retrieval also scouts shared-entity contrasts. The disjoint trial
        # requires a different exposure component for each and every member.
        groups[c.key] = frozenset(pop.group[k] for k in c.members)
        if len(groups[c.key]) != len(c.members):
            continue
        by_key[c.key] = c
    pool = {k: [] for k in quota}
    for c in sorted(by_key.values(), key=lambda x: (-x.weight, x.key)):
        if c.anchor and (c.anchor not in by_key or by_key[c.anchor].kind != "pair"):
            continue
        pool[c.kind].append(c)
    return pool, quota, groups


def solve(pop, cards, plan, *, force=(), node_limit=2_000_000):
    """Exact branch and bound. An exhausted resource limit is never an optimum.

    Branch first on ordered singles, then on pairs and their linked controls.
    The sum of the largest remaining scores without conflicts bounds every
    descendant. Equal optima use first traversal by descending weight then key.
    """
    pool, quota, groups = _prepare(pop, cards, plan)
    available = {c.key: c for rows in pool.values() for c in rows}
    mandatory = set(force) | {c.key for c in pool["single"][: plan.lock]}
    if not mandatory <= available.keys():
        raise Infeasible("mandatory item excluded")
    mandatory.update(
        available[k].anchor for k in tuple(mandatory) if available[k].anchor
    )
    current = set()
    anchors = set()
    used = set()
    counts = Counter()

    def conflict(card):
        return (
            not used.isdisjoint(groups[card.key])
            or counts[card.category] >= plan.caps.get(card.category, math_cap)
            or (card.anchor and (card.anchor in anchors or card.anchor not in current))
        )

    def add(c):
        current.add(c.key)
        used.update(groups[c.key])
        counts[c.category] += 1
        if c.anchor:
            anchors.add(c.anchor)

    def remove(c):
        current.remove(c.key)
        used.difference_update(groups[c.key])
        counts[c.category] -= 1
        if c.anchor:
            anchors.remove(c.anchor)

    math_cap = sum(quota.values())
    total = 0
    for kind in quota:
        for c in pool[kind]:
            if c.key in mandatory:
                if conflict(c) or not quota[kind]:
                    raise Infeasible("mandatory conflict")
                add(c)
                total += c.weight
                quota[kind] -= 1
    stages = []
    for kind, n in quota.items():
        if not n:
            continue
        items = [
            c
            for c in pool[kind]
            if c.key not in mandatory and used.isdisjoint(groups[c.key])
        ]
        sums = [0]
        for c in items:
            sums.append(sums[-1] + c.weight)
        if len(items) < n:
            raise Infeasible("short supply")
        stages.append((n, items, sums))
    suffix = [0] * (len(stages) + 1)
    for i in reversed(range(len(stages))):
        n, _, sums = stages[i]
        suffix[i] = suffix[i + 1] + sums[n]
    best = None
    nodes = 0

    def visit(s, start, need, value):
        nonlocal best, nodes
        nodes += 1
        if nodes > node_limit:
            raise RuntimeError("proof budget exhausted")
        if s == len(stages):
            if best is None or value > best.objective:
                best = Slate(value, tuple(sorted(current)))
            return
        if not need:
            visit(s + 1, 0, stages[s + 1][0] if s + 1 < len(stages) else 0, value)
            return
        _, items, sums = stages[s]
        for j in range(start, len(items) - need + 1):
            if (
                best
                and value + sums[j + need] - sums[j] + suffix[s + 1] <= best.objective
            ):
                break
            c = items[j]
            if conflict(c):
                continue
            add(c)
            visit(s, j + 1, need - 1, value + c.weight)
            remove(c)

    visit(0, 0, stages[0][0] if stages else 0, total)
    if best is None:
        raise Infeasible("no joint completion")
    return best


@dataclass(frozen=True)
class Design:
    """Integer ticket counts. Draw once before outcomes and retain the entire design."""

    tickets: tuple[tuple[Slate, int], ...]

    def probability(self, *keys):
        if not keys:
            raise ValueError("empty target")
        return Fraction(
            sum(w for s, w in self.tickets if set(keys) <= set(s.keys)),
            sum(w for _, w in self.tickets),
        )

    def draw(self, rng):
        t = rng.randrange(sum(w for _, w in self.tickets))
        for s, w in self.tickets:
            if t < w:
                return s
            t -= w
        raise RuntimeError("invalid ticket")


def calibrated(pop, cards, plan, targets, *, exploration=Fraction(1, 100)):
    """Give every declared estimand positive inclusion or fail before grading.

    The optimal slate receives 1-exploration. Divide the remainder equally
    between exact constrained completions, one per target. Marginals and joint
    probabilities follow from the finite mixture. With nonnegative weights
    expected objective is at least (1-exploration) times optimum. This is not
    a guarantee on each realized sample or support for undeclared contrasts.
    """
    if not isinstance(exploration, Fraction) or not 0 < exploration <= 1:
        raise ValueError("positive rational exploration required")
    targets = sorted(set(targets))
    if not targets:
        raise ValueError("missing evaluation population")
    cards = tuple(cards)
    best = solve(pop, cards, plan)
    weights = Counter()
    weights[best] = (exploration.denominator - exploration.numerator) * len(targets)
    for target in targets:
        slate = (
            best if target in best.keys else solve(pop, cards, plan, force=(target,))
        )
        weights[slate] += exploration.numerator
    return Design(
        tuple(
            sorted(((s, w) for s, w in weights.items() if w), key=lambda x: x[0].keys)
        )
    )
