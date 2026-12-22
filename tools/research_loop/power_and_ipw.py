"""Offline pre-registration and probability-weighted scoring.

Ranks alone do not identify statistical power. The planning model assumes
independent, disjoint cards with calibrated Bernoulli probabilities. Shrink
those probabilities toward 1/2 until the target expected change is reached.
All minima refer to this model and the frozen order within each stratum.
Test exactness requires within-match exchangeability under the null.
"""

from __future__ import annotations

import itertools
import math
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

from .schema import sha256_json
from .wave_integrity import audit, commitment

STRATA = ("strong", "ordinary", "control")
TARGETS = {"auc": 0.10, "great20": 2.0}


@dataclass(frozen=True)
class Forecast:
    key: str
    max_e1: float
    residual: float
    control: bool = False
    # Optional independent alternative instead of assuming R4 is calibrated.
    chance: float | None = None

    @property
    def stratum(self):
        return (
            "control"
            if self.control
            else ("ordinary" if self.max_e1 < 0.5 else "strong")
        )


def _validate(pool):
    if not pool or len({r.key for r in pool}) != len(pool):
        raise ValueError("empty or duplicate population")
    for r in pool:
        if (
            not r.key.strip()
            or type(r.control) is not bool
            or not all(
                type(v) in (float, int) and 0 <= v <= 1
                for v in (r.max_e1, r.residual, r.chance if r.chance is not None else 0)
            )
        ):
            raise ValueError("invalid forecast")


def _order(pool, method):
    return sorted(
        range(len(pool)), key=lambda i: (-getattr(pool[i], method), pool[i].key)
    )


def _rank(pool, method, metric):
    result = [0] * len(pool)
    start = 0
    for _, group in itertools.groupby(
        _order(pool, method), lambda i: getattr(pool[i], method)
    ):
        ids = list(group)
        for j, i in enumerate(ids, start):
            # Twice the midrank. For hits use the frozen deterministic tie break.
            result[i] = (
                2 * len(pool) - 2 * start - len(ids) + 1
                if metric == "auc"
                else int(j < 20)
            )
        start += len(ids)
    return result


def contrasts(pool, metric):
    """Match high/low rank-change cards within each design cell, before labels."""
    _validate(pool)
    if metric not in TARGETS or (metric == "great20" and len(pool) < 20):
        raise ValueError("invalid endpoint or deck size")
    x, y = (_rank(pool, name, metric) for name in ("max_e1", "residual"))
    delta = [b - a for a, b in zip(x, y, strict=True)]
    matches = []
    for key in STRATA:
        ids = sorted(
            (i for i, r in enumerate(pool) if r.stratum == key),
            key=lambda i: (delta[i], pool[i].key),
        )
        for i, j in zip(ids[: len(ids) // 2], reversed(ids)):
            if delta[j] > delta[i]:
                matches.append((i, j, delta[j] - delta[i]))
    return delta, matches


@lru_cache(maxsize=1024)
def _cutoff(weights, alpha):
    # Conditional two-sided exact sign permutation, integer-valued statistics.
    dist = {0: 1}
    for w in weights:
        nxt = Counter()
        for t, n in dist.items():
            nxt[t + w] += n
            nxt[t - w] += n
        dist = nxt
    limit = 1 << len(weights)
    tail = 0
    cutoff = sum(weights) + 1
    for t in sorted((v for v in dist if v > 0), reverse=True):
        tail += 2 * dist[t]
        if tail / limit > alpha:
            break
        cutoff = t
    return cutoff


def paired_test(pool, labels, metric):
    """Actual paired test for a fully judged fixed deck. Never impute missing grades."""
    d, matches = contrasts(pool, metric)
    if set(labels) != {x.key for x in pool} or any(
        type(y) is not bool for y in labels.values()
    ):
        raise ValueError("incomplete outcomes")
    y = [int(labels[r.key]) for r in pool]
    wins = sum(y)
    scale = 2 * wins * (len(y) - wins) if metric == "auc" else 1
    obs = sum((y[j] - y[i]) * w for i, j, w in matches)
    dist = {0: 1}
    for i, j, w in matches:
        if y[i] == y[j]:
            continue
        nxt = Counter()
        for k, n in dist.items():
            nxt[k + w] += n
            nxt[k - w] += n
        dist = nxt
    raw = sum(a * b for a, b in zip(d, y))
    return {
        "change": raw / scale if scale else None,
        "matched_direction": int(obs > 0) - int(obs < 0),
        "positive_both": raw > 0 and obs > 0,
        "p": sum(v for t, v in dist.items() if abs(t) >= abs(obs)) / sum(dist.values()),
        "matched": len(matches),
    }


def expected(delta, p, metric):
    """Expected change, counting undefined AUC draws as zero for planning."""
    if metric == "great20":
        return math.fsum(a * b for a, b in zip(delta, p, strict=True))
    # Probability generating polynomial and first moment conditional on hit count.
    mass = [1.0]
    moment = [0.0]
    for d, q in zip(delta, p, strict=True):
        mass.append(0.0)
        moment.append(0.0)
        for j in range(len(mass) - 1, 0, -1):
            moment[j] = (1 - q) * moment[j] + q * (moment[j - 1] + d * mass[j - 1])
            mass[j] = (1 - q) * mass[j] + q * mass[j - 1]
        mass[0] *= 1 - q
    return math.fsum(moment[j] / (2 * j * (len(p) - j)) for j in range(1, len(p)))


def _alternative(pool, d, metric):
    p = [r.chance if r.chance is not None else r.residual for r in pool]
    target = TARGETS[metric]
    maximum = expected(d, p, metric)
    if abs(maximum - target) <= 1e-12:
        return p
    if maximum < target:
        return None
    left, right = 0.0, 1.0
    for _ in range(38):
        mid = (left + right) / 2
        trial = [0.5 + mid * (v - 0.5) for v in p]
        if expected(d, trial, metric) < target:
            left = mid
        else:
            right = mid
    return [0.5 + right * (v - 0.5) for v in p]


def _positive_rejection(active, total, alpha):
    return total >= _cutoff(tuple(sorted(active)), alpha)


def _exact(matches, p, alpha, budget, delta):
    """Track raw change separately from the centered swap statistic.

    Concordant matches and unmatched cards can affect the raw change even
    though they cannot change the conditional p-value.
    """
    states = {((), 0, 0): 1.0}
    remaining = set(range(len(p)))
    for i, j, w in matches:
        remaining.difference_update((i, j))
        outcomes = (
            (0, 0, (1 - p[i]) * (1 - p[j])),
            (0, delta[i] + delta[j], p[i] * p[j]),
            (w, delta[j], (1 - p[i]) * p[j]),
            (-w, delta[i], p[i] * (1 - p[j])),
        )
        nxt = defaultdict(float)
        for (active, total, raw), mass in states.items():
            other = tuple(sorted((*active, w)))
            for change, contribution, prob in outcomes:
                if prob:
                    nxt[
                        other if change else active, total + change, raw + contribution
                    ] += mass * prob
        if len(nxt) > budget:
            return None
        states = nxt
    # Convolve the remaining independent cards only for significant states.
    passed = defaultdict(float)
    for (active, total, raw), mass in states.items():
        if _positive_rejection(active, total, alpha):
            passed[raw] += mass
    for i in sorted(remaining):
        if not delta[i]:
            continue
        updated = defaultdict(float)
        for raw, mass in passed.items():
            updated[raw] += mass * (1 - p[i])
            updated[raw + delta[i]] += mass * p[i]
        if len(updated) > budget:
            return None
        passed = updated
    return math.fsum(v for k, v in passed.items() if k > 0)


def power(pool, metric, *, alpha=0.05, draws=2000, seed=472, budget=12000, error=0.05):
    """Probability of positive full change AND positive significant matched signal."""
    if not 0 < alpha < 1 or not 0 < error < 1 or draws < 1 or budget < 0:
        raise ValueError("bad power parameters")
    d, matches = contrasts(pool, metric)
    probs = _alternative(pool, d, metric)
    if probs is None:
        return {"status": "target_unattainable"}
    effect = expected(d, probs, metric)
    if abs(effect - TARGETS[metric]) > 1e-8:
        raise ValueError("unbracketed alternative")
    value = _exact(matches, probs, alpha, budget, d) if budget else None
    if value is not None:
        return {
            "status": "exact",
            "power": value,
            "bounds": (value, value),
            "effect": effect,
        }
    rng = random.Random(seed)
    hits = 0
    for _ in range(draws):
        active = []
        score = 0
        outcome = [int(rng.random() < v) for v in probs]
        if sum(v * t for v, t in zip(d, outcome)) <= 0:
            continue
        for i, j, w in matches:
            t = outcome[j] - outcome[i]
            if t:
                active.append(w)
                score += t * w
        hits += _positive_rejection(active, score, alpha)
    value = hits / draws
    slack = math.sqrt(math.log(2 / error) / (2 * draws))
    return {
        "status": "simulation",
        "power": value,
        "bounds": (max(0.0, value - slack), min(1.0, value + slack)),
        "effect": effect,
    }


def plan(pool, metric, *, max_size=None, minimum=1, goal=0.8, **settings):
    """Search every split in ascending size. Stop rather than certify ambiguous power.

    For each split take a precommitted prefix per stratum, ordered by immutable
    key. This is conditional on the input pool and this allocation rule. An
    infeasible target is outside the alternative family, never an observed loss.
    """
    _validate(pool)
    if metric not in TARGETS or minimum < 1 or not 0 < goal < 1:
        raise ValueError("bad plan")
    cells = [
        sorted((r for r in pool if r.stratum == s), key=lambda x: x.key) for s in STRATA
    ]
    upper = len(pool) if max_size is None else min(max_size, len(pool))
    family = math.prod(max(1, len(c) - minimum + 1) for c in cells)
    checked = possible = simulations = 0
    for n in range(max(minimum * 3, 20 if metric == "great20" else 2), upper + 1):
        passed = []
        for a in range(minimum, min(n - 2 * minimum, len(cells[0])) + 1):
            for b in range(
                max(minimum, n - a - len(cells[2])),
                min(n - a - minimum, len(cells[1])) + 1,
            ):
                split = (a, b, n - a - b)
                deck = [r for c, k in zip(cells, split) for r in c[:k]]
                test = power(deck, metric, error=0.05 / family, **settings)
                checked += 1
                if "bounds" not in test:
                    continue
                simulations += int(test["status"] == "simulation")
                possible += 1
                passed.append((test, split))
        if passed:
            best, split = max(
                passed, key=lambda v: (v[0]["bounds"][0], v[0]["power"], v[1])
            )
            if max(v["bounds"][1] for v, _ in passed) < goal:
                continue
            proven = best["bounds"][0] >= goal and all(
                t["bounds"][1] <= best["bounds"][0] for t, s in passed if s != split
            )
            return {
                "status": "certified" if proven else "indeterminate",
                "size": n if proven else None,
                "basis": "simultaneous_95" if simulations else "exact",
                "candidate": split,
                "test": best,
                "checked": checked,
                "attainable": possible,
            }
    return {
        "status": "no_supported_split",
        "basis": "simultaneous_95" if simulations else "exact",
        "size": None,
        "checked": checked,
        "attainable": possible,
    }


def _pool(snapshot):
    return sorted(
        (
            Forecast(
                r["key"], r["max_e1"], r["residual"], r["control"], r.get("chance")
            )
            for r in snapshot["forecasts"]
        ),
        key=lambda x: x.key,
    )


def preregister(snapshot, metric, **settings):
    """Return an offline pin for an audited, disjoint prefix design.

    The caller retains the digest and complete inputs outside git before offers.
    This does not assign a deck or prove the time of a freeze.
    """
    if settings.get("goal", 0.8) < 0.8 or settings.get("alpha", 0.05) > 0.05:
        raise ValueError("insufficient study requirements")
    pin = commitment(snapshot)
    audit(snapshot, pin)
    result = plan(_pool(snapshot), metric, **settings)
    if result["status"] != "certified":
        raise ValueError("no certified design")
    body = {
        "version": 2,
        "snapshot": pin,
        "metric": metric,
        "settings": settings,
        "result": result,
    }
    return sha256_json(body), result


def postscore(snapshot, metric, pin, labels, **settings):
    """Reproduce the freeze and require exactly the preregistered prefix labels."""
    check, result = preregister(snapshot, metric, **settings)
    if check != pin:
        raise ValueError("pre-offer commitment changed")
    rows = _pool(snapshot)
    deck = [
        r
        for s, k in zip(STRATA, result["candidate"], strict=True)
        for r in [v for v in rows if v.stratum == s][:k]
    ]
    return paired_test(deck, labels, metric)


def _total(weights, y, probability, alpha):
    """Design-unbiased linear estimate and conservative design-based interval.

    Upper-bound the variance by retaining all positive covariance contributions.
    Works even for mutually exclusive cards. Intersect Chebyshev with the exact
    range allowed by the observed binary outcomes.
    """
    keys = sorted(k for k, v in weights.items() if v)
    pi = {k: float(probability(k)) for k in keys}
    if not all(0 < v <= 1 for v in pi.values()):
        raise ValueError("missing marginal support")
    estimate = math.fsum(weights[k] * y[k] / pi[k] for k in keys if k in y)
    variance = 0.0
    for i, k in enumerate(keys):
        variance += weights[k] ** 2 * (1 / pi[k] - 1)
        for j in keys[:i]:
            joint = float(probability(k, j))
            if (
                not max(0, pi[k] + pi[j] - 1) - 1e-12
                <= joint
                <= min(pi[k], pi[j]) + 1e-12
            ):
                raise ValueError("invalid joint probability")
            variance += 2 * max(
                0, weights[k] * weights[j] * (joint / (pi[k] * pi[j]) - 1)
            )
    known = math.fsum(weights[k] * y[k] for k in keys if k in y)
    lower = known + math.fsum(min(0, weights[k]) for k in keys if k not in y)
    upper = known + math.fsum(max(0, weights[k]) for k in keys if k not in y)
    radius = math.sqrt(variance / alpha)
    ci = (max(lower, estimate - radius), min(upper, estimate + radius))
    if ci[0] > ci[1]:
        ci = (lower, upper)
    return {"estimate": estimate, "ci95": ci}


def evaluate(pool, observed, probability, *, great_total=None):
    """Observed is a complete, response-verified sample from the frozen design.

    probability(*keys) must return the design inclusion probability for the
    intersection, including any response sampling. Unknown denominators only
    support a Hájek ratio. Do not call such a ratio unbiased.
    """
    _validate(pool)
    keys = {r.key for r in pool}
    if (
        len(keys) < 20
        or not observed.keys() <= keys
        or any(type(v) is not bool for v in observed.values())
        or any(not 0 < float(probability(k)) <= 1 for k in observed)
    ):
        raise ValueError("invalid sample")

    def top(rows, method, k):
        return {rows[i].key for i in _order(rows, method)[:k]}

    target = top(pool, "residual", 20)
    hits = {k: 1 for k in target}
    precision = _total({k: 0.05 for k in target}, observed, probability, 0.05)
    if great_total is not None:
        if type(great_total) is not int or not max(
            1, sum(observed.values())
        ) <= great_total <= len(keys) - len(observed) + sum(observed.values()):
            raise ValueError("impossible Great total")
        recall = _total(
            {k: 1 / great_total for k in target}, observed, probability, 0.05
        )
        recall["method"] = "HT"
        low, high = recall["ci95"]
        recall["ci95"] = (low, min(1, high)) if low <= 1 else (0, 1)
    else:
        num = _total(hits, observed, probability, 0.025)
        den = _total(dict.fromkeys(keys, 1), observed, probability, 0.025)
        low, high = den["ci95"]
        recall = {
            "method": "Hajek",
            "estimate": num["estimate"] / den["estimate"] if den["estimate"] else None,
            "ci95": (
                max(0, num["ci95"][0] / high) if high else 0,
                min(1, num["ci95"][1] / low) if low else 1,
            ),
        }
    ordinary = [r for r in pool if r.stratum == "ordinary"]
    lift = None
    if len(ordinary) >= 10:
        a, b = (top(ordinary, m, 10) for m in ("max_e1", "residual"))
        lift = _total(
            {k: (int(k in b) - int(k in a)) / 10 for k in a | b},
            observed,
            probability,
            0.05,
        )
    return {"precision20": precision, "recall20": recall, "ordinary_delta10": lift}


if __name__ == "__main__":
    from .wave_integrity import main

    main()
