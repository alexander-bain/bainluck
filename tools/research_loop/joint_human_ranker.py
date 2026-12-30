"""Offline shared-utility ordinal and Bradley–Terry research benchmark.

The warehouse rubric orders Great > Keep > Dull. Fix and Drop are distinct
competing hazards, not ordered taste labels. Two cumulative logits use a
positive cut gap. Pair comparisons use utility differences; the two joint
verdicts contribute tail likelihoods, never synthetic single-card grades.
No outcome, control flag, guess, revealed odds or freshness in card features.
"""

import math
import random
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256

from . import residual_synergy as residual
from .grade_checks import _utc
from .real_wave_adapter import GRADES, Closure, norm, require


@dataclass(frozen=True, repr=False)
class Item:
    features: tuple
    groups: frozenset
    veto: bool = False


@dataclass(frozen=True, repr=False)
class Duel:
    a: Item
    b: Item
    verdict: str
    flagged: bool = False


@dataclass(frozen=True, repr=False)
class Fit:
    beta: tuple
    intercept: float
    gap: float
    hazards: tuple

    def great(self, item):
        if item.veto:
            return 0.0
        x = (1.0, *item.features)
        risk = sum(
            math.exp(min(40, sum(a * b for a, b in zip(x, h, strict=True))))
            for h in self.hazards
        )
        z = self.intercept + sum(
            a * b for a, b in zip(self.beta, item.features, strict=True)
        )
        return 1 / ((1 + risk) * (1 + math.exp(max(-40, min(40, -z)))))


def fit(grades, duels, *, ridge=2.0, held=frozenset()):
    """Joint penalized likelihood. Reject contaminated training at the fit boundary."""
    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit, logsumexp

    require(ridge > 0 and grades, "empty or unregularized fit")
    d = len(grades[0][0].features)

    def row(item):
        require(
            len(item.features) == d
            and all(math.isfinite(v) for v in item.features)
            and item.groups
            and not held.intersection(item.groups),
            "invalid or held training item",
        )
        return np.asarray(item.features, dtype=float)

    high = []
    low = []
    binary = []
    ordinal = []
    observed = []
    for item, g in grades:
        require(g in GRADES, "unknown grade")
        x = row(item)
        if item.veto:
            continue
        observed.append(
            ([1.0, *x], ("fix", "drop").index(g) + 1 if g in ("fix", "drop") else 0)
        )
        if g in GRADES[:3]:
            ordinal.append((x, g))
    for t in duels:
        a, b = row(t.a), row(t.b)
        if t.flagged or t.a.veto or t.b.veto:
            continue
        if t.verdict in ("a_better", "b_better"):
            binary.append(a - b if t.verdict == "a_better" else b - a)
        elif t.verdict in ("both_great", "both_dull"):
            (high if t.verdict == "both_great" else low).extend([a, b])
        else:
            raise ValueError("unknown verdict")
    require(bool(ordinal), "no usable ordinal grades")

    def mat(xs):
        return np.array(xs).reshape((-1, d))

    G = mat([x for x, g in ordinal if g == "great"] + high)
    D = mat([x for x, g in ordinal if g == "dull"] + low)
    K = mat([x for x, g in ordinal if g == "keep"])
    B = mat(binary)
    X = np.array([x for x, _ in observed])
    y = np.array([i for _, i in observed])
    # Fixed origin for two risk intercepts keeps rare hazards regularized.
    prior = np.zeros(3 * d + 4)
    prior[d : d + 2] = (-1.0, 1.0)
    prior[d + 2 :: d + 1] = -3.0

    def objective(theta):
        w = theta[:d]
        c, h = theta[d : d + 2]
        risks = theta[d + 2 :].reshape((2, d + 1))
        grad = ridge * (theta - prior)
        loss = ridge * 0.5 * ((theta - prior) @ (theta - prior))
        # P(Keep) = sigmoid(z+h) sigmoid(-z) (1-exp(-h)).
        for M, sign, cut, intercept in (
            (G, 1, 0, 1),
            (D, -1, 1, 1),
            (K, 1, 1, 1),
            (K, -1, 0, 1),
            (B, 1, 0, 0),
        ):
            v = sign * (M @ w + intercept * c + cut * h)
            loss += np.logaddexp(0, -v).sum()
            u = -sign * expit(-v)
            grad[:d] += M.T @ u
            grad[d] += intercept * u.sum()
            grad[d + 1] += cut * u.sum()
        loss -= len(K) * math.log(-math.expm1(-h))
        grad[d + 1] -= len(K) / math.expm1(h)
        logits = np.column_stack([np.zeros(len(X)), X @ risks.T])
        logp = logits - logsumexp(logits, axis=1, keepdims=True)
        loss -= logp[np.arange(len(y)), y].sum()
        res = np.exp(logp)
        res[np.arange(len(y)), y] -= 1
        grad[d + 2 :] += (res[:, 1:].T @ X).ravel()
        return loss, grad

    result = minimize(
        objective,
        prior,
        jac=True,
        method="L-BFGS-B",
        bounds=[(None, None)] * (d + 1) + [(1e-5, 40.0)] + [(None, None)] * (2 * d + 2),
        options={"maxiter": 500, "ftol": 1e-12},
    )
    require(result.success and np.isfinite(result.x).all(), "fit did not converge")
    v = result.x
    return Fit(
        tuple(v[:d]), v[d], v[d + 1], tuple(map(tuple, v[d + 2 :].reshape(2, d + 1)))
    )


def style(text):
    # No word/identity dictionary, both sources share only these shape features.
    words = norm(text).split()
    return (
        min(2.0, len(words) / 14),
        sum(any(c.isdigit() for c in w) for w in words) / max(1, len(words)),
        sum(len(w) > 8 for w in words) / max(1, len(words)),
        min(1.0, text.count("(") / 2),
    )


def design(card, archive):
    f = card.face
    labels = [r["label"] for r in f.get("preview_rows") or []]
    text = (
        " ".join(labels) if len(card.ids) > 1 and labels else f.get("prompt_text") or ""
    )
    x = style(text)
    probs = card.entry.get("probabilities", ())
    pair = len(probs) == 2
    gap = abs(probs[0] - probs[1]) if pair else 0.0
    scores = archive.components(card)
    complete = pair and len(scores) == 2 and None not in scores
    if complete:
        require(
            all(math.isfinite(v) and 0 <= v <= 1 for v in scores), "invalid component"
        )
    anchor = (max(scores), min(scores)) if complete else (0.0, 0.0)
    tension = (
        (sum(residual._entropy(p) for p in probs) / 2 * gap * (1 - gap) ** 4)
        if pair
        else 0.0
    )
    features = (
        *x,
        float(len(card.ids) > 1),
        float(complete),
        *anchor,
        gap,
        10 * tension,
    )
    return Item(features, archive.roots(card.ids))


def _instant(stamp):
    try:
        return _utc(stamp)
    except (ValueError, TypeError, OverflowError):
        return None


def _earlier(stamp, cutoff):
    t = _instant(stamp)
    return t is not None and t < cutoff


def arena(archive, strict, *, cutoff=None):
    resolved = Counter(
        (a.get("market_id"), norm(a.get("raw_title"))) for a in archive.atoms.values()
    )
    for t in archive.arena:
        if cutoff is not None and not _earlier(t.get("graded_at"), cutoff):
            continue
        if t["is_check"] or t["revised"]:
            continue
        items = []
        for s in "ab":
            root = archive.groups.find(("arena", str(t[f"card_{s}_id"])))
            binding = (t[f"card_{s}_id"], norm(t[f"card_{s}_title"]))
            if root in archive.reserved or (strict and resolved[binding] != 1):
                break
            items.append(
                Item((*style(t[f"card_{s}_title"]), *(0.0,) * 6), frozenset([root]))
            )
        if len(items) == 2 and items[0].groups.isdisjoint(items[1].groups):
            yield Duel(*items, t["verdict"], bool(t["issue_tags"]))


def split(items, n=5):
    """Co-locate transitive connected members. Hash ties independently of labels."""
    require(type(n) is int and n > 0, "invalid fold count")
    links = Closure()
    for x in items:
        require(bool(x.groups), "no groups")
        links.join(x.groups)
    roots = [links.find(min(x.groups)) for x in items]
    sizes = Counter(roots)
    require(len(sizes) >= n, "too few components")
    jobs = sorted(sizes, key=lambda k: (-sizes[k], sha256(repr(k).encode()).digest()))
    loads = [0] * n
    assignment = {}
    for k in jobs:
        j = min(range(n), key=lambda i: loads[i])
        assignment[k] = j
        loads[j] += sizes[k]
    return [assignment[k] for k in roots], roots


def reduced(train, test):
    """#16342 intercept + max/min + gap, offset tension only.

    No timestamped age, geometry, priors or valence for the full common
    inventory. Gate against both anchor-only and anchor+gap training designs.
    """
    import numpy as np

    def basis(items):
        return np.array([[1.0, *x.features[6:9]] for x in items]), np.array(
            [[x.features[9]] for x in items]
        )

    X, F = basis([x for x, _ in train])
    T, Z = basis(test)
    y = np.asarray([g == "great" for _, g in train], dtype=float)
    require(len(set(y)) == 2, "single class training fold")
    w = residual._logistic(X, y, 0)
    if (
        residual.partial_gate(X[:, :3], y, F)[0][0]
        and residual.partial_gate(X, y, F)[0][0]
    ):
        m = F.mean()
        s = max(F.std(), 1e-8)
        return T @ w + (Z - m) / s @ residual._logistic((F - m) / s, y, X @ w)
    return T @ w


def benchmark(
    archive,
    *,
    novel=False,
    draws=1000,
    time_ordered=False,
    exploratory=False,
    leave_last_wave_out=False,
):
    """Descriptive same-pool OOF. Saved component forecasts are different vintages.

    Main AUC compares only scores from the same wave and fitted fold. Pooled
    OOF cutoffs are descriptive. With time_ordered, reserve the final wave
    entirely and fit only on disjoint rows saved before its earliest freeze.
    leave_last_wave_out is a descriptive ordinal split by wave number when
    save timestamps are absent. Neither final-wave mode accepts undated duels. The unmatched Arena sensitivity cannot
    certify story disjointness beyond known links. Never select on these runs.
    """
    require(archive.linked, "explicit audience confirmation required")
    eligible = archive.novel if novel else archive.development
    source = [c for c in archive.cards if eligible(c)]
    holdout = time_ordered or leave_last_wave_out
    cutoff = None
    if holdout:
        dates = [
            _instant(c.forecast.get("frozen_at"))
            for c in archive.cards
            if c.wave == "w9"
        ]
        if not dates or None in dates:
            return {"available": False, "missing_cutoff": True}
        cutoff = min(dates)
        source = [
            c
            for c in source
            if c.wave == "w9"
            or _earlier(c.graded_at, cutoff)
            or (not time_ordered and c.graded_at is None)
        ]

    target = [
        c
        for c in source
        if c.kind == "combos"
        and c.wave in ("w4", "w5", "w9")
        and len(c.ids) == 2
        and len(archive.components(c)) == 2
        and None not in archive.components(c)
    ]
    previous = []
    if holdout:
        previous = [c for c in target if c.wave != "w9"]
        target = [c for c in target if c.wave == "w9"]
    target.sort(key=lambda c: (c.wave, c.entry["draft_id"]))
    items = [design(c, archive) for c in target]
    nfolds = 1 if holdout else 5
    folds, roots = split(items, nfolds)
    # Exclude an auxiliary row if any member touches a held component.
    aux = [
        (design(c, archive), c.answer)
        for c in source
        if (not holdout or c.wave != "w9")
        and (c.kind != "combos" or c.wave not in ("w4", "w5", "w9"))
    ]
    duelsets = {
        k: list(arena(archive, strict, cutoff=cutoff))
        for k, strict in (("ordinal_arena", True), ("unresolved_sensitivity", False))
        if strict or exploratory
    }
    scores = [
        {
            "max_e1": x.features[6],
            "legacy_e2": c.entry[f"e2_v{int(c.wave[1:]) - 1}_p_great"],
        }
        for c, x in zip(target, items, strict=True)
    ]
    support = []
    for fold in range(nfolds):
        take = [i for i, j in enumerate(folds) if j == fold]
        test = [items[i] for i in take]
        held = frozenset().union(*(x.groups for x in test))
        train = [(items[i], c.answer) for i, c in enumerate(target) if folds[i] != fold]
        if holdout:
            train = [
                (design(c, archive), c.answer)
                for c in previous
                if archive.roots(c.ids).isdisjoint(held)
            ]
        require(all(x.groups.isdisjoint(held) for x, _ in train), "group crossing")
        if holdout and len({g == "great" for _, g in train}) != 2:
            return {
                "available": False,
                "eligible_training_pairs": len(train),
                "held": len(take),
            }
        for i, v in zip(take, reduced(train, test), strict=True):
            scores[i]["residual_tension"] = float(v)
        residual_n = len(train)
        train.extend((x, y) for x, y in aux if x.groups.isdisjoint(held))
        info = {"held": len(take), "ordinal": len(train), "residual": residual_n}
        for name, turns in {"ordinal": [], **duelsets}.items():
            valid = [
                t
                for t in turns
                if not t.flagged and (t.a.groups | t.b.groups).isdisjoint(held)
            ]
            info[name + "_duels"] = len(valid)
            model = fit(train, valid, held=held)
            for i in take:
                scores[i][name] = float(model.great(items[i]))
        support.append(info)
    result = {"training": support, "groups": len(set(roots)), "folds": nfolds}
    for mode in ("all", "model", "ordinary", "ordinary_model", "w9_model"):
        ids = [
            i
            for i, c in enumerate(target)
            if ("model" not in mode or not c.control)
            and ("ordinary" not in mode or scores[i]["max_e1"] < 0.5)
            and ("w9" not in mode or c.wave == "w9")
        ]
        result[mode] = metrics(ids, target, scores, folds, roots, draws)
    return result


def metrics(ids, target, scores, folds, roots, draws):
    """Pair-weighted AUC and paired component bootstrap conditional on saved fits."""
    import numpy as np

    def comparable(i, j):
        return target[i].wave == target[j].wave and folds[i] == folds[j]

    pos = [i for i in ids if target[i].answer == "great"]
    neg = [j for j in ids if target[j].answer != "great"]
    pairs = [(i, j) for i in pos for j in neg if comparable(i, j)]
    keys = sorted({roots[i] for i in ids})
    rng = random.Random(472)
    require(draws > 0, "no resamples")
    boot = [Counter(rng.choices(keys, k=len(keys))) for _ in range(draws)]
    weights = np.array([[b[roots[i]] * b[roots[j]] for i, j in pairs] for b in boot])
    total = weights.sum(axis=1)
    ok = total > 0
    result = {
        "n": len(ids),
        "great": len(pos),
        "comparisons": len(pairs),
        "bootstrap_valid": int(ok.sum()),
    }
    simulations = {}
    for name in scores[0]:

        def s(i, name=name):
            return scores[i][name]

        order = sorted(ids, key=lambda i: (-s(i), i))
        credit = np.array([float(s(i) > s(j)) + 0.5 * (s(i) == s(j)) for i, j in pairs])
        sims = (weights[ok] @ credit) / total[ok]
        simulations[name] = sims

        def interval(v):
            return (
                np.quantile(v, [0.025, 0.975]).tolist()
                if len(v) >= draws * 0.9
                else None
            )

        keep = [
            v
            for v, (_, j) in zip(credit, pairs, strict=True)
            if target[j].answer == "keep"
        ]
        rec = {
            "pooled_oof_auc": sum(
                float(s(i) > s(j)) + 0.5 * (s(i) == s(j)) for i in pos for j in neg
            )
            / (len(pos) * len(neg))
            if pos and neg
            else None,
            "auc": float(credit.mean()) if pairs else None,
            "great_vs_keep": float(sum(keep) / len(keep)) if keep else None,
            "auc_ci": interval(sims),
        }
        for k in (10, 20):
            if len(ids) >= k:
                n = Counter(target[i].answer for i in order[:k])
                rec[f"pooled_oof_{k}"] = {
                    **{g: n[g] for g in GRADES},
                    "precision": n["great"] / k,
                    "recall": n["great"] / len(pos) if pos else None,
                }
        result[name] = rec
    if pairs:
        for name, sims in simulations.items():
            for ref in ("max_e1", "residual_tension", "ordinal"):
                if name != ref:
                    result[name]["vs_" + ref] = {
                        "delta_auc": result[name]["auc"] - result[ref]["auc"],
                        "ci": interval(sims - simulations[ref]),
                    }
    return result
