"""Exact offline packing and an explicit, finite randomized evaluation design.

Weights are nonnegative fixed-point integers. Matched control links must come
from the frozen leg matcher, after the caller's reader and source checks. This
module never relaxes quotas, fabricates links or silently returns a heuristic.
"""

from __future__ import annotations

from collections import Counter, defaultdict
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


def _large(available, quota, groups, caps, mandatory, node_limit):
    """Sparse integer model for larger slates with overlapping candidates.

    HiGHS branches on the LP relaxation. Require zero requested gap, check the
    integer witness independently and reject unproven incumbents. Prefer lower
    aggregate input rank among equal scores. Sort rows and columns canonically
    so residual ties do not depend on input, dict or hash iteration order.
    """
    try:
        import numpy as np
        from scipy.optimize import Bounds, LinearConstraint, milp
        from scipy.sparse import coo_matrix
    except ImportError:
        return None
    cards = sorted(available.values(), key=lambda c: (-c.weight, c.key))
    pos = {c.key: i for i, c in enumerate(cards)}
    if len(cards) < sum(quota.values()):
        raise Infeasible("short supply")
    budget = sum(quota.values())
    multiplier = len(cards) * budget + 1
    objective = [c.weight * multiplier + len(cards) - i for i, c in enumerate(cards)]
    if max(objective) * budget >= 2**50:
        # Avoid lossy conversion for especially large fixed point weights.
        return None
    rows = defaultdict(dict)
    bound = {}
    for kind, n in quota.items():
        bound["count", kind] = (n, n)
    for i, c in enumerate(cards):
        rows["count", c.kind][i] = 1
        for root in groups[c.key]:
            rows["group", root][i] = 1
            bound["group", root] = (0, 1)
        if c.category in caps:
            rows["cap", c.category][i] = 1
            bound["cap", c.category] = (0, min(budget, caps[c.category]))
        if c.anchor:
            rows["match", c.anchor][pos[c.anchor]] = -1
            rows["match", c.anchor][i] = 1
            bound["match", c.anchor] = (-1, 0)
    order = sorted(bound)
    r, j, v = zip(*((r, j, v) for r, k in enumerate(order) for j, v in rows[k].items()))
    incidence = coo_matrix((v, (r, j)), shape=(len(order), len(cards))).tocsc()
    lo, hi = zip(*(bound[k] for k in order))
    result = milp(
        [-v for v in objective],
        integrality=np.ones(len(cards)),
        bounds=Bounds([int(c.key in mandatory) for c in cards], 1),
        constraints=LinearConstraint(incidence, lo, hi),
        options={"mip_rel_gap": 0.0, "node_limit": node_limit},
    )
    if result.status == 2:
        raise Infeasible("no joint completion")
    if not result.success or result.mip_gap != 0:
        raise RuntimeError("integer proof incomplete")
    picks = [i for i, x in enumerate(result.x) if x > 0.5]
    members = [cards[i] for i in picks]
    keys = {c.key for c in members}
    occupied = [k for c in members for k in groups[c.key]]
    anchors = [c.anchor for c in members if c.anchor]
    categories = Counter(c.category for c in members)
    score = sum(objective[i] for i in picks)
    if (
        not mandatory <= keys
        or Counter(c.kind for c in members) != Counter(quota)
        or len(occupied) != len(set(occupied))
        or len(set(anchors)) != len(anchors)
        or not set(anchors) <= keys
        or any(categories[k] > n for k, n in caps.items())
        or abs(result.fun + score) > 0.25
        or abs(result.mip_dual_bound + score) > 0.25
    ):
        raise RuntimeError("inconsistent optimality certificate")
    return Slate(sum(c.weight for c in members), tuple(sorted(keys)))


def solve(pop, cards, plan, *, force=(), node_limit=2_000_000):
    """Exact branch and bound. An exhausted resource limit is never an optimum.

    Branch first on ordered singles, then on pairs and their linked controls.
    The sum of the largest remaining scores without conflicts bounds every
    descendant. Small instances use first traversal by descending weight then key.
    At 32 slots and above, use the sparse solver when SciPy is available.
    """
    pool, quota, groups = _prepare(pop, cards, plan)
    available = {c.key: c for rows in pool.values() for c in rows}
    mandatory = set(force) | {c.key for c in pool["single"][: plan.lock]}
    if not mandatory <= available.keys():
        raise Infeasible("mandatory item excluded")
    mandatory.update(
        available[k].anchor for k in tuple(mandatory) if available[k].anchor
    )
    if sum(quota.values()) >= 32:
        result = _large(available, quota, groups, plan.caps, mandatory, node_limit)
        if result is not None:
            return result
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
