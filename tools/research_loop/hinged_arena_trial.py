"""Blind shared-anchor designs and sensitivity under an explicit win model.

Anchor utility cancels only under additive Bradley–Terry utility. Standalone
comparisons estimate the incremental value of a whole card including format.
No conversion of a preference to a grade, or of a tie into a win.
"""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from math import comb, exp, isfinite
from random import Random


@dataclass(frozen=True, repr=False)
class Candidate:
    key: str
    anchor: str
    structural: str
    baseline: str | None
    offset: float
    contrast: tuple[float, ...]


def _p(x):
    return 1 / (1 + exp(-min(40, max(-40, x))))


def _pack(options, n):
    """Recover a full slate after a greedy dead end. Exact scalar D objective.

    For several axes the fallback maximizes trace under the same constraints,
    not the determinant. Refuse if the solver cannot certify feasibility.
    """
    if len(options) < n:
        raise ValueError("insufficient disjoint design")
    import numpy as np

    try:
        from scipy.optimize import Bounds, LinearConstraint, milp
        from scipy.sparse import csc_matrix
    except ImportError as e:
        raise ValueError("disjoint packing requires offline solver") from e
    index = {}
    rows = []
    cols = []
    for j, (_, roots, _) in enumerate(options):
        for k in sorted(roots, key=repr):
            rows.append(index.setdefault(k, len(index)))
            cols.append(j)
    m = len(options)
    A = csc_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(index), m))
    fit = milp(
        -np.array([v @ v for _, _, v in options]),
        bounds=Bounds(0, 1),
        integrality=1,
        constraints=[
            LinearConstraint(A, -np.inf, 1),
            LinearConstraint(np.ones((1, m)), n, n),
        ],
        options={"mip_rel_gap": 0.0},
    )
    if not fit.success:
        raise ValueError(
            "insufficient disjoint design" if fit.status == 2 else "packing uncertified"
        )
    x = np.rint(fit.x)
    if sum(x) != n or np.any(A @ x > 1):
        raise ValueError("invalid packing")
    return [options[j][0] for j in np.flatnonzero(x)]


def compile_duels(pool, groups, blocked, *, seed, n=50, ridge=1.0):
    """Greedy D-optimal design via the matrix determinant lemma.

    groups maps eligible legs to complete transitive story components.
    blocked is a set of reserved, active, unsafe or previously seen components.
    Return a blind order and a private key separately. Refuse a short design.
    """
    import numpy as np

    if (
        not pool
        or type(n) is not int
        or n <= 0
        or not 0 < ridge < float("inf")
        or type(seed) is not int
    ):
        raise ValueError("invalid design")
    order = sorted(pool, key=lambda c: c.key)
    width = len(order[0].contrast)
    if not width or len({c.key for c in order}) != len(order):
        raise ValueError("ambiguous design")
    options = []
    for c in order:
        legs = (c.anchor, c.structural) + (() if c.baseline is None else (c.baseline,))
        roots = frozenset(groups.get(k) for k in legs)
        if (
            not all(legs)
            or len(roots) != len(legs)
            or not all(roots)
            or roots & blocked
        ):
            continue
        if (
            not c.key
            or len(c.contrast) != width
            or not all(isfinite(x) for x in (*c.contrast, c.offset))
        ):
            raise ValueError("invalid design row")
        p = _p(c.offset)
        v = np.array(c.contrast) * ((p * (1 - p)) ** 0.5)
        if np.any(v):
            options.append((c, roots, v))
    inv = np.eye(width) / ridge
    used = set()
    selected = []
    for _ in range(n):
        available = (o for o in options if not used.intersection(o[1]))
        pick = max(available, key=lambda o: o[2] @ inv @ o[2], default=None)
        if pick is None:
            selected = _pack(options, n)
            break
        c, roots, v = pick
        u = inv @ v
        inv -= np.outer(u, u) / (1 + v @ u)
        selected.append(c)
        used.update(roots)
    rng = Random(seed)
    rng.shuffle(selected)
    blind = []
    private = {}
    for i, c in enumerate(selected):
        code = sha256(f"{seed}/{i}".encode()).hexdigest()[:24]
        arms = (
            (c.anchor, c.structural),
            (c.anchor,) if c.baseline is None else (c.anchor, c.baseline),
        )
        flip = rng.getrandbits(1)
        blind.append((code, *arms[:: 1 - 2 * flip]))
        private[code] = (c.key, flip, c.offset, c.contrast)
    return blind, private


def exact_cluster_p(margins):
    """One-sided random sign test, conditional on each independent block magnitude."""
    histogram = Counter({0: 1})
    margins = tuple(margins)
    for value in margins:
        if type(value) is not int:
            raise ValueError("integer margins required")
        nxt = Counter()
        for total, count in histogram.items():
            nxt[total + value] += count
            nxt[total - value] += count
        histogram = nxt
    return sum(c for t, c in histogram.items() if t >= sum(margins)) / sum(
        histogram.values()
    )


def binom(n, k, p):
    return comb(n, k) * p**k * (1 - p) ** (n - k)


def iid(n, p, alpha=0.05):
    """Neyman-Pearson upper bound, ties randomized at the critical count."""
    if type(n) is not int or not n > 0 or not 0.5 <= p <= 1 or not 0 < alpha < 1:
        raise ValueError("invalid alternative")
    size = power = 0.0
    for k in range(n, -1, -1):
        mass = binom(n, k, 0.5)
        if size + mass > alpha:
            return {
                "size": size,
                "power": power,
                "randomized_bound": power + (alpha - size) * binom(n, k, p) / mass,
            }
        size += mass
        power += binom(n, k, p)
    raise ArithmeticError("no critical count")


def correlated(n, p, rho, alpha=0.05):
    """Independent two-vote blocks. Within each block, copy with probability rho.

    Condition on number of unanimous blocks. Mixed blocks have zero margin.
    Randomized bounds use an independent coin at the threshold. Operational
    power below uses the conservative, nonrandomized sign test.
    """
    if (
        type(n) is not int
        or n < 2
        or n % 2
        or not 0 <= rho <= 1
        or not 0.5 <= p <= 1
        or not 0 < alpha < 1
    ):
        raise ValueError("invalid block model")

    def rate(q):
        both = q * q + rho * q * (1 - q)
        same = 1 - 2 * q * (1 - q) * (1 - rho)
        return sum(
            binom(n // 2, k, same) * iid(k, both / same, alpha)["power"]
            for k in range(1, n // 2 + 1)
        )

    return {"size": rate(0.5), "power": rate(p)}


def simulation(*, n=50, replicates=5000, seed=472, sd=2.0, rho=0.35, p=0.6):
    """Two complementary simulations with different endpoints.

    Information for a unit slope at zero with known anchor strength and
    independent Uniform[0,1] pair scores (difference for random arms, full
    unit contrast for designed arms). Power for a specified preference rate
    on designed duels, with correlated votes and cluster sign randomization.
    """
    if replicates < 1 or not isfinite(sd) or sd < 0:
        raise ValueError("invalid simulation")
    exact = correlated(n, p, rho)
    rng = Random(seed)
    trials = Counter()
    info = balanced = 0.0
    # Exact one-sided critical values conditional on nonzero blocks.
    critical = {
        k: next(
            (
                j
                for j in range(k + 1)
                if sum(comb(k, l) for l in range(j, k + 1)) <= 0.05 * 2**k
            ),
            k + 1,
        )
        for k in range(n // 2 + 1)
    }
    for _ in range(replicates):
        for _ in range(n):
            q = _p(rng.gauss(0, sd) - rng.gauss(0, sd))
            d = rng.random() - rng.random()
            info += q * (1 - q) * d * d
            balanced += q * (1 - q)
        for label, q in (("size", 0.5), ("power", p)):
            wins = same = 0
            for _ in range(n // 2):
                x = rng.random() < q
                y = x if rng.random() < rho else rng.random() < q
                if x == y:
                    same += 1
                    wins += x
            trials[label] += wins >= critical[same]
    return {
        "n": n,
        "replicates": replicates,
        "exact": exact,
        "simulated": {k: trials[k] / replicates for k in ("size", "power")},
        "designed_vs_random": n * replicates * 0.25 / info,
        "hinge_only_same_contrast": n * replicates * 0.25 / balanced,
        "iid": iid(n, p),
        "iid_logit_increment": iid(n, _p(0.1)),
    }


def design_efficiency(pool, groups, *, seed, n=50):
    """One coefficient, fixed known nuisance offsets. Compare on the same pool.

    Random arms independently draw anchors and contrasts. Retain offsets in
    the denominator. The random baseline gets the same number of judgments.
    """
    import numpy as np

    if any(len(c.contrast) != 1 or c.baseline is None for c in pool):
        raise ValueError("expected pair versus pair and one axis")
    _, key = compile_duels(pool, groups, set(), seed=seed, n=n)

    def fisher(offset, d):
        p = _p(offset)
        return p * (1 - p) * d * d

    designed = sum(fisher(o, v[0]) for _, _, o, v in key.values()) / n
    pop = sorted(pool, key=lambda c: c.key)
    if len(
        {groups[x] for c in pool for x in (c.anchor, c.structural, c.baseline)}
    ) != 3 * len(pool):
        raise ValueError("expected disjoint simulation")
    # Uniform over distinct anchors and random side of each available pair.
    offsets = np.array([c.offset for c in pop])
    z = np.array([c.contrast[0] for c in pop])
    # The nuisance offsets in this comparison are anchor effects drawn
    # separately from partner contrasts. Both arms share the same stock.
    if len(pop) < 2 or np.any(offsets):
        raise ValueError("matched partner offsets required")
    rng = Random(seed)
    nuisance = [rng.gauss(0, 2) for _ in pop]
    info = sum(
        fisher(nuisance[i] - nuisance[j], d)
        for i in range(len(pop))
        for j in range(i)
        for d in (0.0, z[i], -z[j], z[i] - z[j])
    ) / (2 * len(pop) * (len(pop) - 1))
    if info <= 0:
        raise ValueError("no variation")
    return {
        "selected": designed,
        "random": float(info),
        "ratio": float(designed / info),
    }
