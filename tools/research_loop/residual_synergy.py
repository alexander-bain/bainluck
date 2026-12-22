"""Offline incremental pair scoring. No data access or provider dependencies.

Inputs are pre-offer, disambiguated semantic facts and frozen standalone
probabilities from an independent training population. Pass every catalog link
(including secondary entities, unlabelled connectors and reserved stories) to
the split builder. Never supply preference votes or part grades as pair labels.
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby

from .split_guard import subject_keys


@dataclass(frozen=True)
class Leg:
    key: str
    story: str
    entity: str
    predicate: str
    domain: str
    e1: float
    probability: float
    prior: float
    # Canonical, verified facts. Unknown or ambiguous bridges stay empty.
    bridges: tuple[str, ...] = ()
    entity_aliases: tuple[str, ...] = ()
    event: str = ""
    side: str = ""
    proposition: str = ""
    implies: tuple[str, ...] = ()
    deadline_family: str = ""
    predicate_scope: str = ""
    valence: int = 0
    age: float = 0.0
    reserved: bool = False


@dataclass(frozen=True)
class Pair:
    a: Leg
    b: Leg
    distance: float  # normalized angular distance, not raw cosine

    @property
    def key(self):
        return tuple(sorted((self.a.key, self.b.key)))


@dataclass(frozen=True)
class Judgment:
    pair: Pair
    great: bool
    audience: str


def veto(a: Leg, b: Leg):
    """Only compare canonical event/condition scopes, never a shared name alone."""
    if a.key == b.key or (a.proposition and a.proposition == b.proposition):
        return "duplicate"
    if a.deadline_family and a.deadline_family == b.deadline_family:
        return "nested"
    if (a.proposition and a.proposition in b.implies) or (
        b.proposition and b.proposition in a.implies
    ):
        return "entailment"
    if a.event and a.event == b.event and a.side and b.side and a.side != b.side:
        return "opposed"
    if (
        a.entity == b.entity
        and a.predicate == b.predicate
        and a.predicate_scope == b.predicate_scope
    ):
        return "clone"
    return None


def _entropy(p):
    return -sum(t * math.log2(t) for t in (p, 1 - p) if t)


def _valence(x):
    if x.valence:
        return x.valence
    if x.predicate in {"bankruptcy", "default", "firing", "exit", "scandal"}:
        return -1
    return int(x.predicate in {"award", "championship", "record", "breakthrough"})


FEATURES = ("fate_contrast", "redundancy", "bridge_arc", "tension", "surprise")


def design(pair):
    """Return anchor, structural features and age nuisance. Symmetric in the legs."""
    a, b = pair.a, pair.b
    if veto(a, b) or a.reserved or b.reserved:
        raise ValueError("inadmissible pair")
    for leg in (a, b):
        if (
            not all(
                isinstance(v, str) and v.strip()
                for v in (leg.key, leg.story, leg.entity, leg.domain, leg.predicate)
            )
            or leg.valence not in (-1, 0, 1)
            or not 0 <= leg.age < math.inf
            or not all(
                type(v) in (float, int) and 0 <= v <= 1
                for v in (leg.e1, leg.probability, leg.prior)
            )
        ):
            raise ValueError("incomplete frozen facts")
    d = pair.distance
    if not 0 <= d <= 1:
        raise ValueError("invalid distance")
    p, q = a.probability, b.probability
    gap = abs(p - q)
    same = a.entity == b.entity
    bridge = same or bool((set(a.bridges) & set(b.bridges)) - {""})
    polarity = _valence(a) * _valence(b)
    uncertainty = (_entropy(p) + _entropy(q)) / 2
    reversal = (p - q) * (a.prior - b.prior)
    return (
        (max(a.e1, b.e1), min(a.e1, b.e1), gap),
        (
            int(same and polarity < 0),
            int(same and polarity > 0),
            4 * d * (1 - d) if bridge and a.domain != b.domain else 0.0,
            uncertainty * gap * (1 - gap) ** 4,
            -reversal * uncertainty,
        ),
        (min(a.age, b.age), max(a.age, b.age)),
    )


def components(catalog):
    """Union over the full supplied inventory before selecting labelled pairs."""
    parent = {}
    first = {}
    entries = {}

    def find(k):
        while k != parent[k]:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for a in sorted(catalog, key=lambda x: x.key):
        if a.key in entries or not a.key.strip() or not a.story.strip():
            raise ValueError("missing or repeated identity")
        entries[a.key] = a
        parent[a.key] = a.key
        marks = {("story", a.story)}
        for name in (a.entity, *a.entity_aliases):
            tokens = subject_keys(name)
            if not tokens or "unknown" in tokens:
                raise ValueError("unresolved identity")
            marks.update(("entity", s) for s in tokens)
        for token in sorted(marks):
            x, y = find(a.key), find(first.setdefault(token, a.key))
            parent[max(x, y)] = min(x, y)
    return entries, {k: find(k) for k in entries}


def partition(rows, catalog):
    entries, roots = components(catalog)
    blocked = {roots[k] for k, v in entries.items() if v.reserved}
    if len({r.audience for r in rows}) != 1 or not rows[0].audience:
        raise ValueError("one audience required")
    parent = {v: v for v in roots.values()}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    seen = set()
    for r in rows:
        if type(r.great) is not bool or r.pair.key in seen:
            raise ValueError("one direct binary Great observation per pair")
        seen.add(r.pair.key)
        for a in (r.pair.a, r.pair.b):
            if entries.get(a.key) != a or roots[a.key] in blocked:
                raise ValueError("unknown, changed or held component")
        x, y = (find(roots[k]) for k in r.pair.key)
        parent[max(x, y)] = min(x, y)
    groups = [find(roots[r.pair.key[0]]) for r in rows]
    sizes = Counter(groups)
    if len(sizes) < 5:
        raise ValueError("need five independent components")
    load = [0] * 5
    assignment = {}
    for group in sorted(
        sizes, key=lambda k: (-sizes[k], sha256(k.encode()).digest(), k)
    ):
        fold = load.index(min(load))
        assignment[group] = fold
        load[fold] += sizes[group]
    return groups, [assignment[g] for g in groups]


def _logistic(x, y, offset):
    """Ridge logistic IRLS with a fixed offset. No interaction with the held fold."""
    import numpy as np

    w = np.zeros(x.shape[1])
    for _ in range(60):
        p = 1 / (1 + np.exp(-np.clip(offset + x @ w, -35, 35)))
        h = x.T @ ((p * (1 - p))[:, None] * x) + np.eye(len(w))
        step = np.linalg.solve(h, x.T @ (y - p) - w)
        w += step
        if np.linalg.norm(step) < 1e-9:
            return w
    raise ValueError("logistic fit did not converge")


def partial_gate(x, y, features, threshold=0.05):
    """Training-only Frisch-Waugh-Lovell residuals. Reject constants and proxies."""
    import numpy as np

    z = np.column_stack((y, features))
    residual = z - x @ np.linalg.lstsq(x, z, rcond=None)[0]
    scale = np.linalg.norm(residual, axis=0)
    norm = residual / np.maximum(scale, 1e-10)
    r = norm[:, 0] @ norm[:, 1:]
    return (scale[1:] > 1e-9) & (scale[0] > 1e-9) & (abs(r) >= threshold), r


@dataclass(frozen=True)
class Model:
    anchor: tuple
    center: tuple
    scale: tuple
    correction: tuple
    admitted: tuple

    def scores(self, pair):
        x, z, _ = design(pair)
        logit = sum(a * b for a, b in zip(self.anchor, (1, *x), strict=True))
        delta = sum(
            w * (f - m) / s
            for w, f, m, s in zip(
                self.correction, z, self.center, self.scale, strict=True
            )
        )
        return tuple(
            1 / (1 + math.exp(-max(-35, min(35, v)))) for v in (logit, logit + delta)
        )


def fit(train, allowed=FEATURES):
    """Freeze the anchor first. Only the second-stage coefficients see the residual."""
    import numpy as np

    if len({r.audience for r in train}) != 1 or {r.great for r in train} != {
        True,
        False,
    }:
        raise ValueError("one audience and both labels required")
    x, f, age = map(np.asarray, zip(*(design(r.pair) for r in train)))
    y = np.array([r.great for r in train], dtype=float)
    X = np.column_stack((np.ones(len(x)), x))
    anchor = _logistic(X, y, 0)
    mask, _ = partial_gate(X[:, :3], y, f)
    clean, _ = partial_gate(np.column_stack((X, age)), y, f)
    mask &= clean & np.array([name in allowed for name in FEATURES])
    m = f.mean(axis=0)
    s = np.maximum(f.std(axis=0), 1e-8)
    w = np.zeros(f.shape[1])
    if mask.any():
        w[mask] = _logistic(((f - m) / s)[:, mask], y, X @ anchor)
    return Model(
        tuple(anchor),
        tuple(m),
        tuple(s),
        tuple(w),
        tuple(n for n, k in zip(FEATURES, mask) if k),
    )


def _credits(scores, keys, k):
    """Twice midrank and deterministic top-k membership for fixed predictions."""
    order = sorted(range(len(scores)), key=lambda j: (-scores[j], keys[j]))
    rank = [0] * len(order)
    hit = [0] * len(order)
    pos = 0
    for _, indices in groupby(order, key=scores.__getitem__):
        items = list(indices)
        for i in items:
            rank[i] = 2 * len(order) - 2 * pos - len(items) + 1
        pos += len(items)
    for i in order[:k]:
        hit[i] = 1
    return rank, hit


def _metrics(y, scores, keys, k):
    n = sum(y)
    rank, hit = _credits(scores, keys, k)
    wins = sum(v * r for v, r in zip(y, rank)) - n * (n + 1)
    auc = wins / (2 * n * (len(y) - n)) if 0 < n < len(y) else None
    hits = sum(v * h for v, h in zip(y, hit)) if len(y) >= k else None
    return auc, hits


def exact_swaps(weights, y, matches):
    """Two-sided exact conditional test. Swap whole matched label vectors.

    Within each fold and identical stratum profile, pair components without
    consulting labels. Fixed denominators make both statistics linear. The
    null assumes exchangeable vectors within these matches, conditional on
    frozen ranks. This is descriptive for OOF ranks, not a refitting test.
    """
    dist = {0: 1}
    obs = 0
    for left, right in matches:
        d = sum(
            (weights[i] - weights[j]) * (int(y[i]) - int(y[j]))
            for i, j in zip(left, right, strict=True)
        )
        if not d:
            continue
        obs += d
        nxt = Counter()
        for t, n in dist.items():
            nxt[t + d] += n
            nxt[t - d] += n
        dist = nxt
    return sum(n for t, n in dist.items() if abs(t) >= abs(obs)) / sum(dist.values())


def inference(rows, groups, folds, scores, k, draws, seed):
    if draws < 100:
        raise ValueError("insufficient bootstrap repetitions")
    keys = [r.pair.key for r in rows]
    y = [r.great for r in rows]
    clusters = defaultdict(list)
    for j, g in enumerate(groups):
        clusters[g].append(j)

    def stratum(j):
        p = rows[j].pair
        return (folds[j], max(p.a.e1, p.b.e1) < 0.5)

    strata = defaultdict(list)
    for g in sorted(clusters):
        ids = sorted(clusters[g], key=lambda j: (stratum(j), keys[j]))
        strata[tuple(map(stratum, ids))].append(ids)
    matches = [
        (a, b) for cells in strata.values() for a, b in zip(cells[::2], cells[1::2])
    ]
    values = [_metrics(y, s, keys, k) for s in scores]
    weights = [_credits(s, keys, k) for s in scores]
    rng = random.Random(seed)
    boot = [[], []]
    group_ids = sorted(clusters)
    for _ in range(draws):
        idx = [j for g in rng.choices(group_ids, k=len(group_ids)) for j in clusters[g]]
        outcomes = [y[j] for j in idx]
        ids = [keys[j] for j in idx]
        a, b = (_metrics(outcomes, [s[j] for j in idx], ids, k) for s in scores)
        for col in (0, 1):
            if a[col] is not None:
                boot[col].append(b[col] - a[col])
    result = {"n": len(rows), "clusters": len(group_ids), "swaps": len(matches)}
    for col, label in enumerate(("auc", f"great_at_{k}")):
        a, b = [v[col] for v in values]
        if a is None:
            result[label] = None
            continue
        delta = [v - u for u, v in zip(weights[0][col], weights[1][col])]
        diffs = sorted(boot[col])
        ci = (
            [diffs[round(q * (len(diffs) - 1))] for q in (0.025, 0.975)]
            if len(diffs) >= 0.9 * draws
            else None
        )
        result[label] = {
            "anchor": a,
            "residual": b,
            "delta": b - a,
            "ci95": ci,
            "p": exact_swaps(delta, y, matches) if matches else None,
            "valid_draws": len(diffs),
        }
        if col:
            result[label]["precision"] = [a / k, b / k]
    return result


def grouped_cv(observations, catalog, *, draws=1000, seed=472, ablate=True):
    rows = sorted(observations, key=lambda r: r.pair.key)
    groups, folds = partition(rows, catalog)
    ablations = {"full": FEATURES}
    if ablate:
        for name in FEATURES:
            ablations["without_" + name] = tuple(n for n in FEATURES if n != name)
    report = {}
    for label, names in ablations.items():
        scores = [None] * len(rows)
        admitted = Counter()
        for fold in range(5):
            train = [r for i, r in enumerate(rows) if folds[i] != fold]
            model = fit(train, names)
            admitted.update(model.admitted)
            for i, r in enumerate(rows):
                if folds[i] == fold:
                    scores[i] = model.scores(r.pair)
        result = {"admitted_folds": dict(admitted)}
        for part, k in (("overall", 20), ("ordinary", 10)):
            keep = [
                i
                for i, r in enumerate(rows)
                if part == "overall" or max(r.pair.a.e1, r.pair.b.e1) < 0.5
            ]

            def select(xs, keep=keep):
                return [xs[i] for i in keep]

            result[part] = inference(
                select(rows),
                select(groups),
                select(folds),
                tuple(zip(*select(scores))) if keep else ([], []),
                k,
                draws,
                seed,
            )
        report[label] = result
    return report
