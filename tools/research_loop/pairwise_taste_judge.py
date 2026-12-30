"""Grouped offline card choices. Only the development adapter can admit rows.

Fit one audience at a time. Hold out whole connected stories before forming
comparisons. Neither method, position, freshness nor a grade enters a profile.
The preference probability is conditional on there being a winner.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from .joint_human_ranker import split, style
from .real_wave_adapter import require

LEVEL = {"dull": 0, "drop": 0, "keep": 1, "great": 2}
ARMS = ("anchor", "structure", "hybrid")


@dataclass(frozen=True, repr=False)
class Profile:
    key: str
    groups: frozenset
    stratum: tuple
    structure: tuple
    anchor: float | None = None
    vector: tuple = ()

    def __post_init__(self):
        require(
            self.key and self.groups and self.stratum and self.structure,
            "missing card evidence",
        )
        require(
            all(math.isfinite(x) for x in (*self.structure, *self.vector)),
            "nonfinite features",
        )
        require(
            not self.vector or len(self.vector) == 768 and math.hypot(*self.vector) > 0,
            "invalid geometry",
        )
        require(self.anchor is None or 0 <= self.anchor <= 1, "invalid anchor")


def profile(archive, card, vectors):
    """No implicit zero for absent E1, no embedding access before admission."""
    require(
        archive.linked and archive.development(card) and len(card.ids) in (1, 2),
        "not development",
    )
    roots = archive.roots(card.ids)
    meta = [archive.meta.get(k, {}) for k in card.ids]
    require(
        all(m.get("is_sealed_eval", 0) == 0 for m in meta)
        and len(roots) == len(card.ids),
        "unsafe members",
    )
    e = card.entry
    single = len(card.ids) == 1
    anchor = None
    if single:
        anchor = e.get(
            "e1_v9_p_great" if card.wave == "w9" else "e1_v" + card.wave[1:] + "_score"
        )
    else:
        scores = archive.components(card)
        if len(scores) == 2 and None not in scores:
            anchor = max(scores)
    odds = (e.get("p_market"),) if single else tuple(e.get("probabilities", ()))
    good = len(odds) == len(card.ids) and all(
        type(x) in (float, int) and 0 <= x <= 1 for x in odds
    )
    suspense = sum(4 * p * (1 - p) for p in odds) / len(odds) if good else 0.5
    spread = max(odds) - min(odds) if good else 0.0
    text = (
        (card.face.get("prompt_text") or "")
        if single
        else " ".join(r["label"] for r in card.face.get("preview_rows") or [])
    )
    category = (e.get("macro_domain") or e.get("category") or "").casefold()
    topics = tuple(
        float(k in category)
        for k in (
            "sport",
            "politic",
            "cultur",
            "econ",
            "tech",
            "entertain",
            "science",
            "finance",
        )
    )

    def mean(field, scale=4.0):
        vals = [m[field] for m in meta if type(m.get(field)) in (float, int)]
        return sum(vals) / len(vals) / scale if vals else 0.5

    entities = {
        v
        for m in meta
        for k in ("sem__primary_entity", "sem__secondary_entity", "entity_key")
        if (v := m.get(k))
    }
    niche = any(
        m.get("atom_kind") == "field_outcome_leg"
        or "prop" in str(m.get("sem__predicate_family", "")).casefold()
        for m in meta
    )
    x = (
        *style(text),
        float(single),
        suspense,
        spread,
        mean("sem__familiarity_score"),
        mean("sem__stakes_score"),
        mean("sem__rooting_interest_score"),
        mean("sem__is_arbitrary_line", 1),
        float(niche),
        min(1.0, len(entities) / max(1, len(text.split()))),
        *topics,
    )
    vector = ()
    if all(k in vectors for k in card.ids):
        rows = [vectors[k] for k in card.ids]
        require(all(len(v) == 768 for v in rows), "incomplete vector")
        pooled = tuple(math.fsum(col) for col in zip(*rows, strict=True))
        length = math.hypot(*pooled)
        require(length > 0, "empty vector")
        vector = tuple(v / length for v in pooled)
    return Profile(
        e.get("draft_id") or card.wave + card.kind + e["card_id"],
        roots,
        (card.wave, card.kind, "single" if single else "pair"),
        x,
        anchor,
        vector,
    )


def _sigmoid(x):
    q = 1 / (1 + math.exp(-abs(x)))
    return q if x >= 0 else 1 - q


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b, strict=True))


def _features(card, arm) -> list[float]:
    """One numeric vector per arm. The dimensionality belongs to the fitted arm."""
    if arm == "anchor":
        require(card.anchor is not None, "missing E1")
        return [card.anchor]
    if arm == "hybrid":
        require(len(card.vector) == 768, "missing geometry")
        return [*card.structure, *card.vector]
    require(arm == "structure", "invalid arm")
    return list(card.structure)


def _symmetric(a, b):
    return (
        1.0,
        *(x + y for x, y in zip(a.structure, b.structure, strict=True)),
        *(abs(x - y) for x, y in zip(a.structure, b.structure, strict=True)),
    )


def _groups(items):
    return frozenset(g for item in items for g in item.groups)


def pairs(items):
    """Only independent members of the same wave and card type."""
    # Compute independence before stratification. A card of a different
    # kind or vintage can connect two otherwise disjoint endpoints.
    items = tuple(items)
    if not items:
        return
    _, roots = split(items, 1)
    component = {x.key: r for x, r in zip(items, roots, strict=True)}
    require(len(component) == len(items), "repeated comparison key")
    buckets = defaultdict(list)
    for item in items:
        buckets[item.stratum].append(item)
    for k in sorted(buckets):
        for a, b in combinations(sorted(buckets[k], key=lambda c: c.key), 2):
            if component[a.key] != component[b.key]:
                yield a, b


@dataclass(frozen=True)
class Choice:
    p_a: float
    both_dull: float
    decision: str


@dataclass(frozen=True, repr=False)
class Judge:
    arm: str
    weights: tuple
    both: tuple
    scale: float
    seen: frozenset
    keys: frozenset

    def choose(self, a, b, *, tau=0.8):
        require(
            0.5 < tau <= 1 and a.key != b.key and a.groups.isdisjoint(b.groups),
            "invalid comparison",
        )
        require(
            self.seen.isdisjoint(a.groups | b.groups)
            and not {a.key, b.key} & self.keys,
            "fitted comparison",
        )
        diff = _dot(self.weights, _features(a, self.arm)) - _dot(
            self.weights, _features(b, self.arm)
        )
        p = _sigmoid(self.scale * diff)
        dull = _sigmoid(_dot(self.both, _symmetric(a, b)))
        choice = "both_dull" if dull >= 0.8 else "abstain"
        if dull < 0.5 and max(p, 1 - p) >= tau:
            choice = "a" if p > 0.5 else "b"
        return Choice(p, dull, choice)


def _ridge(x, y):
    import numpy as np

    # Logistic ridge, fixed penalty and a global Lipschitz bound.
    require(len(x) > 0, "empty fit")
    m = np.asarray(x, dtype=float)
    target = np.asarray(y, dtype=float)
    beta = np.zeros(m.shape[1])
    step = 1 / (4 + 0.25 * np.linalg.norm(m, ord="fro") ** 2)
    z = beta
    for j in range(150):
        grad = m.T @ (1 / (1 + np.exp(np.clip(-m @ z, -40, 40))) - target) + 4 * z
        nxt = z - step * grad
        z = nxt + (j / (j + 3)) * (nxt - beta)
        beta = nxt
    return tuple(map(float, beta))


def fit(train, calibration, grades, *, arm="structure", held=()):
    """Training and calibration components must be distinct. No test labels."""
    require(arm in ARMS, "unknown arm")
    parts = [tuple(x) for x in (train, calibration, held)]
    all_cards = [r for block in parts for r in block]
    require(len({c.key for c in all_cards}) == len(all_cards), "repeated key")
    require(
        all(_groups(p).isdisjoint(_groups(q)) for p, q in combinations(parts, 2)),
        "component leak",
    )
    learn, cal, _ = parts
    require(
        set(grades) == {c.key for c in (*learn, *cal)}
        and set(grades.values()) <= LEVEL.keys(),
        "grade leak or unknown response",
    )

    def diff(a, b):
        return tuple(
            x - y for x, y in zip(_features(a, arm), _features(b, arm), strict=True)
        )

    def delta(a, b):
        return LEVEL[grades[a.key]] - LEVEL[grades[b.key]]

    x, y, both, dead = [], [], [], []
    for a, b in pairs(learn):
        d = delta(a, b)
        if d and arm != "anchor":
            x.append(diff(a, b))
            y.append(int(d > 0))
        both.append(_symmetric(a, b))
        dead.append(int(LEVEL[grades[a.key]] == LEVEL[grades[b.key]] == 0))
    weights = (1.0,) if arm == "anchor" else _ridge(x, y)
    logits = [
        (_dot(weights, diff(a, b)), delta(a, b) > 0)
        for a, b in pairs(cal)
        if delta(a, b)
    ]
    require(logits, "no calibration comparisons")
    # One nonnegative inverse temperature and no intercept, preserving swaps.
    lo, hi = 0.0, 32.0
    for _ in range(45):
        t = (lo + hi) / 2
        gradient = math.fsum(z * (_sigmoid(z * t) - v) for z, v in logits) + 0.1 * t
        if gradient > 0:
            hi = t
        else:
            lo = t
    return Judge(
        arm, weights, _ridge(both, dead), lo, _groups((*learn, *cal)), frozenset(grades)
    )


def crossfit(items, grades, *, arm="structure"):
    ordered = sorted(items, key=lambda c: c.key)
    require(set(grades) == {x.key for x in ordered}, "wrong audience or coverage")
    assignment, roots = split(ordered, 5)
    components = {r.key: k for r, k in zip(ordered, roots, strict=True)}
    for j in range(5):
        train, cal, test = [], [], []
        for row, fold in zip(ordered, assignment, strict=True):
            (test if fold == j else cal if fold == (j + 1) % 5 else train).append(row)
        labels = {r.key: grades[r.key] for r in (*train, *cal)}
        model = fit(train, cal, labels, arm=arm, held=test)
        yield j, model, test, components


def _flags(cards, judge):
    losses = defaultdict(int)
    for a, b in combinations(cards, 2):
        choice = judge.choose(a, b)
        if choice.decision == "a":
            losses[b.key] += 1
        if choice.decision == "b":
            losses[a.key] += 1
    return [losses[c.key] >= 8 for c in cards]


def screen_discover_top10_with_judge(cards, judge, *, validation=()):
    """Return a review mask only. No ordering changes or automatic drops.

    Fixed before evaluation: require eight high-confidence losses. Validate
    the same model on independent pages with all ten outcomes. Count pages
    with any flag as the independent units. Require zero Great flags and a
    Wilson lower 95% bound of at least .8 for all-dull flagged pages.
    """
    require(len(cards) == 10, "incomplete first ten")
    withheld = ("abstain",) * 10
    if judge.arm != "structure":
        return withheld
    # Never transfer a standalone validation licence to a whole card or
    # vice versa. The wave may differ, but the audience and task may not.
    scope = cards[0].stratum[1:]
    if not scope or scope[-1] not in {"single", "pair"}:
        return withheld
    groups = set(judge.seen)
    keys = set(judge.keys)

    def fresh(page):
        if len(page) != 10:
            return False
        for c in page:
            if c.stratum[1:] != scope or c.key in keys or c.groups & groups:
                return False
            keys.add(c.key)
            groups.update(c.groups)
        return True

    if not fresh(cards):
        return withheld
    n = good = 0
    for page, grades in validation:
        if (
            not fresh(page)
            or set(grades) != {c.key for c in page}
            or not set(grades.values()) <= LEVEL.keys()
        ):
            return withheld
        flags = [
            grades[c.key] for c, v in zip(page, _flags(page, judge), strict=True) if v
        ]
        if "great" in flags:
            return withheld
        if flags:
            n += 1
            good += all(LEVEL[g] == 0 for g in flags)
    if n < 50:
        return withheld
    p = good / n
    z = 1.96
    lower = (
        p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    ) / (1 + z * z / n)
    if lower < 0.8:
        return withheld
    return tuple("review" if v else "abstain" for v in _flags(cards, judge))


def selective_curve(records, *, draws=1000):
    """Descriptive OOF threshold. Never a screening licence.

    Records are (left component, right component, p_left, left_won).
    Resample component nodes and weight each edge by the product of its
    endpoint multiplicities. Re-select the broadest passing cutoff per draw.
    Ties move together. Report how often no cutoff works.
    """
    import numpy as np

    require(type(draws) is int and draws > 0, "invalid draws")
    if not records:
        return {"n": 0, "tau": None, "curve": []}
    index = {
        g: i
        for i, g in enumerate(sorted({v for a, b, _, _ in records for v in (a, b)}))
    }
    ordered = sorted(records, key=lambda r: -max(r[2], 1 - r[2]))
    require(
        all(a != b and 0 <= p <= 1 and y in (0, 1) for a, b, p, y in ordered),
        "invalid comparison",
    )
    confidence = np.array([max(p, 1 - p) for _, _, p, _ in ordered])
    correct = np.array(
        [0.5 if p == 0.5 else float((p > 0.5) == bool(y)) for _, _, p, y in ordered]
    )
    cuts = np.flatnonzero(
        np.r_[confidence[1:] != confidence[:-1], True] & (confidence > 0.5)
    )

    def rates(w):
        total = w.cumsum()[cuts]
        wins = (correct * w).cumsum()[cuts]
        accepted = np.flatnonzero((total > 0) & (5 * wins >= 4 * total))
        return wins, total, (int(cuts[accepted[-1]]) if len(accepted) else None)

    wins, total, choice = rates(np.ones(len(ordered)))
    curve = [
        (float(confidence[i]), int(t), float(w / t))
        for i, t, w in zip(cuts, total, wins, strict=True)
    ]
    left = np.array([index[a] for a, _, _, _ in ordered])
    right = np.array([index[b] for _, b, _, _ in ordered])
    rng = np.random.default_rng(472)
    acc = []
    thresholds = []
    selected = []
    for _ in range(draws):
        counts = rng.multinomial(len(index), np.full(len(index), 1 / len(index)))
        w = counts[left] * counts[right]
        if w.sum():
            acc.append(np.average(correct, weights=w))
            _, _, i = rates(w)
            if i is not None:
                thresholds.append(confidence[i])
            if choice is not None and w[: choice + 1].sum():
                selected.append(
                    np.average(correct[: choice + 1], weights=w[: choice + 1])
                )

    def interval(xs):
        return np.quantile(xs, [0.025, 0.975]).tolist() if xs else None

    ece = 0.0
    bins = np.minimum((confidence * 10).astype(int), 9)
    for bucket in set(bins):
        mask = bins == bucket
        ece += mask.mean() * abs(correct[mask].mean() - confidence[mask].mean())
    return {
        "n": len(ordered),
        "components": len(index),
        "accuracy": float(correct.mean()),
        "accuracy_ci": interval(acc),
        "ece": float(ece),
        "brier": math.fsum((p - y) ** 2 for _, _, p, y in ordered) / len(ordered),
        "tau": float(confidence[choice]) if choice is not None else None,
        "tau_ci_conditional": interval(thresholds),
        "bootstrap_passing": len(thresholds),
        "selected_accuracy": float(correct[: choice + 1].mean())
        if choice is not None
        else None,
        "selected_ci_fixed": interval(selected),
        "coverage": (choice + 1) / len(ordered) if choice is not None else 0.0,
        "curve": curve,
    }
