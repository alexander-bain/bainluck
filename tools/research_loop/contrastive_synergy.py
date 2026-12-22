"""Canonical scope traps and a symmetric contrastive correction to the stronger leg.

Requires reviewed event scopes, timestamps and units upstream. Missing scope
is an abstention. No English substring inference, hidden grade or clock input.
"""

import math
import unicodedata
from dataclasses import dataclass
from datetime import date
from hashlib import sha256


def canonical(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing canonical scope")
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


@dataclass(frozen=True, repr=False)
class Condition:
    subject: str
    predicate: str
    scope: str
    deadline: date | None = None
    direction: str = ""
    threshold: float | None = None
    unit: str = ""
    round_index: int | None = None

    def dimensions(self):
        head = tuple(map(canonical, (self.subject, self.predicate, self.scope)))
        result = {}
        if self.deadline is not None:
            if type(self.deadline) is not date:
                raise ValueError("canonical calendar date required")
            result["deadline"] = self.deadline.toordinal()
        if self.threshold is not None:
            if (
                self.direction not in ("above", "below")
                or type(self.threshold) not in (int, float)
                or not math.isfinite(self.threshold)
            ):
                raise ValueError("invalid threshold")
            result["threshold", canonical(self.unit), self.direction] = (
                self.threshold * (-1 if self.direction == "above" else 1)
            )
        elif self.direction or self.unit:
            raise ValueError("missing threshold")
        if self.round_index is not None:
            if type(self.round_index) is not int or self.round_index < 0:
                raise ValueError("invalid tournament order")
            result["advance"] = -self.round_index
        return head, result


def trap(left, right):
    """In the same monotone family, all bounds must be weaker in one direction.

    Opposed one-sided bounds on one measurement are excluded as well.
    Scopes distinguish seasons, measurement windows and hidden qualifiers.
    """
    a, x = left.dimensions()
    b, y = right.dimensions()
    if a != b:
        return False
    if (
        left.direction
        and right.direction
        and left.direction != right.direction
        and canonical(left.unit) == canonical(right.unit)
    ):
        return True

    def implies(strict, loose):
        return all(k in strict and strict[k] <= v for k, v in loose.items())

    return implies(x, y) or implies(y, x)


def bilinear(rows, *, project=None):
    """Symmetric diagonal bilinear form in a fixed orthogonal basis plus a hinge.

    With a projection U the interaction matrix is U diag(beta) U.T.
    Never rotate on held data. Missing embeddings have no fitted correction.
    """
    import numpy as np

    features = []
    for scores, probs, v in rows:
        if (
            len(scores) != 2
            or len(probs) != 2
            or len(v) != 2
            or not all(0 <= x <= 1 for x in (*scores, *probs))
        ):
            raise ValueError("invalid leg")
        u, w = (np.asarray(x, dtype=float) for x in v)
        if (
            u.ndim != 1
            or u.shape != w.shape
            or not u.size
            or not np.isfinite([u, w]).all()
        ):
            raise ValueError("invalid vector")
        if project is not None:
            u, w = project @ u, project @ w
        m = min(scores)
        h = max(0.0, 0.5 - m)
        gap = abs(probs[0] - probs[1])
        features.append(np.r_[u * w, u @ w, h, h * gap, h * (u @ w)])
    return np.stack(features)


def coefficients(X, y, groups, *, penalty=10.0, strata=None):
    """Ridge pairwise logistic loss. Never contrast a component with itself."""
    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit

    if (
        len(X) != len(y)
        or len(groups) != len(y)
        or not set(y) <= {0, 1}
        or not 0 < penalty < math.inf
    ):
        raise ValueError("invalid contrastive design")
    strata = [0] * len(y) if strata is None else strata
    if len(strata) != len(y):
        raise ValueError("missing stratum")
    pos, neg = np.flatnonzero(y), np.flatnonzero(np.asarray(y) == 0)
    # Equal class pairs, averaged by the number of all available contrasts.
    pairs = [
        (i, j)
        for i in pos
        for j in neg
        if groups[i] != groups[j] and strata[i] == strata[j]
    ]
    if not pairs:
        return np.zeros(X.shape[1])
    i, j = np.asarray(pairs).T
    D = X[i] - X[j]

    def objective(beta):
        z = D @ beta
        return (
            np.logaddexp(0, -z).mean() + penalty * (beta @ beta) / 2,
            penalty * beta - D.T @ expit(-z) / len(z),
        )

    fit = minimize(objective, np.zeros(X.shape[1]), jac=True, method="L-BFGS-B")
    if not fit.success or not np.isfinite(fit.x).all():
        raise ValueError("contrastive fit failed")
    return fit.x


def _delta(X, y, g, train, test, strata):
    import numpy as np

    mu = X[train].mean(0)
    Z = np.clip((X - mu) / np.maximum(X[train].std(0), 1e-8), -5, 5)
    w = coefficients(
        Z[train], y[train], [g[i] for i in train], strata=[strata[i] for i in train]
    )
    return Z[test] @ w


def predict(train, y, groups, test, *, guard=True, strata=None):
    """Three inner connected folds select zero or one prespecified bounded correction.

    For mixed vintages supply the training wave of each row as strata.
    Comparisons in both loss and guard then stay inside the same wave.
    Zero is the default. Require positive held-fold concordance gain in every
    inner fold. This is shrinkage, not a guarantee about new observations.
    """
    import numpy as np

    strata = [0] * len(train) if strata is None else strata
    if len(strata) != len(train) or any(s is None for s in strata):
        raise ValueError("missing stratum")
    if len(train) != len(y) or len(y) != len(groups):
        raise ValueError("misaligned rows")
    base = np.array([max(x[0]) for x in train + test], dtype=float)
    if not np.all(np.isfinite(base) & (base >= 0) & (base <= 1)):
        raise ValueError("invalid baseline")
    result = base[len(train) :].copy()
    ids = [i for i, x in enumerate(train + test) if all(v is not None for v in x[2])]
    ti = [i for i in ids if i < len(train)]
    dest = [i - len(train) for i in ids if i >= len(train)]
    g = [groups[i] for i in ti]
    if not dest or len(set(g)) < 3:
        return result
    strata = [strata[i] for i in ti]
    rows = train + test
    X = bilinear([rows[i] for i in ids])
    y = np.asarray(y)[ti]
    base = base[ti]
    if guard:
        order = sorted(set(g), key=lambda k: sha256(repr(k).encode()).digest())
        fold = {k: i % 3 for i, k in enumerate(order)}
        for f in range(3):
            ix = [i for i, r in enumerate(g) if fold[r] != f]
            val = [i for i, r in enumerate(g) if fold[r] == f]
            old = base[val]
            new = np.clip(old + 0.05 * np.tanh(_delta(X, y, g, ix, val, strata)), 0, 1)

            def margin(s, val=val):
                return sum(
                    np.sign(s[i] - s[j])
                    for i, u in enumerate(val)
                    for j, v in enumerate(val)
                    if y[u] > y[v] and g[u] != g[v] and strata[u] == strata[v]
                )

            if margin(new) <= margin(old):
                return result
    delta = _delta(
        X, y, g, list(range(len(ti))), list(range(len(ti), len(ids))), strata
    )
    result[dest] = np.clip(result[dest] + 0.05 * np.tanh(delta), 0, 1)
    return result


def triads(archive):
    """Count exact, distinct, independently graded component matches before scoring."""
    if not archive.linked:
        raise ValueError("unlinked audience")
    from collections import defaultdict

    parts = defaultdict(list)
    for c in archive.cards:
        if (
            c.wave == "w2"
            and c.kind == "synergy"
            and c.answer is not None
            and len(c.ids) == 1
        ):
            parts[c.ids[0]].append(c)
    out = {
        "pairs": 0,
        "covered": 0,
        "eligible": 0,
        "ordinary": 0,
        "great_from_ordinary": 0,
    }
    for c in archive.cards:
        if c.wave != "w2" or c.kind != "combos" or len(c.ids) != 2 or not c.answer:
            continue
        out["pairs"] += 1
        if len(set(c.ids)) != 2 or not all(len(parts[k]) == 1 for k in c.ids):
            continue
        out["covered"] += 1
        children = [parts[k][0] for k in c.ids]
        if not all(archive.development(t) for t in [c, *children]):
            continue
        out["eligible"] += 1
        if all(t.answer in ("keep", "dull") for t in children):
            out["ordinary"] += 1
            out["great_from_ordinary"] += int(c.answer == "great")
    return out
