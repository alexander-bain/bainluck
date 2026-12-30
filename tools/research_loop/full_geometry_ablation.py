"""Offline fixed-fold sensitivity analysis. No writes, lookup by title or live feed.

Pass a reconciled Archive, pinned Files and the grouped ranker module from
the human trial. The availability fallback never fills in a missing prior.
The timing provenance of inputs cannot be inferred from offsets.
"""

import itertools
import json
import math
from collections import Counter
from hashlib import sha256

from . import residual_synergy as residual
from .grade_checks import _utc


def check(condition):
    if not condition:
        raise ValueError("invalid or incomplete offline binding")


def vectors(index, raw, forbidden):
    """Offsets are row numbers. Validate the entire layout before any selection."""
    import numpy as np

    off = index["offsets"]
    n = index["count"]
    check(
        index["dtype"] == "<768e"
        and index["dims"] == 768
        and index["bytes_per_vector"] == 1536
    )
    check(n == len(off) and len(raw) == 1536 * n and not forbidden.intersection(off))
    check(
        all(type(i) is int for i in off.values()) and set(off.values()) == set(range(n))
    )
    data = np.frombuffer(raw, dtype="<f2").reshape(n, 768).astype(float)
    norms = np.linalg.norm(data, axis=1)
    check(np.all(np.isfinite(norms) & (norms > 0)))
    data /= norms[:, None]
    return {k: data[i] for k, i in off.items()}


def uncertainty(p):
    check(type(p) in (float, int) and 0 <= p <= 1)
    tail = min(p, 1 - p)
    return (residual._entropy(p), min(1.0, max(-1.0, (tail - 0.10) / 0.05)))


def features(probs, priors, vec, *, cross=False, bridge=False, polarity=0):
    """No credit for an unverified link. Angular spread also tested unconditionally."""
    check(len(probs) == len(priors) == len(vec) and len(vec) in (1, 2))
    out = {
        "uncertainty": tuple(
            sum(x) / len(x) for x in zip(*(uncertainty(p) for p in probs))
        )
    }
    if all(v is not None for v in priors):
        check(all(type(v) in (float, int) and 0 <= v <= 1 for v in priors))
        gap = [abs(p - v) for p, v in zip(probs, priors)]
        out["intuition"] = (sum(gap) / len(gap),)
        if len(probs) == 2:
            reversal = (probs[0] - probs[1]) * (priors[0] - priors[1])
            out["intuition"] += (max(gap), -reversal * out["uncertainty"][0])
    if len(probs) == 2:
        p, q = probs
        entropy = out["uncertainty"][0]
        out["tension"] = (entropy * abs(p - q) * (1 - abs(p - q)) ** 4,)
        if all(v is not None for v in vec):
            d = math.acos(max(-1.0, min(1.0, float(vec[0] @ vec[1])))) / math.pi
            arc = 4 * d * (1 - d)
            out["geometry"] = (
                d,
                arc,
                arc * int(cross and bridge),
                int(polarity < 0),
                int(polarity > 0),
            )
    elif vec[0] is not None:
        out["geometry"] = vec[0]
    return out


def residualize(base, y, features, train, test, blocks, single):
    """One training-only mask and ridge offset per ablation. No missingness indicator."""
    import numpy as np

    train = np.array(train)
    w = residual._logistic(base[train], y[train], 0)
    offset = base @ w
    prediction = offset.copy()
    for block in blocks:
        use = [i for i in train if block in features[i]]
        dest = [i for i in test if block in features[i]]
        if not dest or len(set(y[use])) < 2:
            continue
        X = base[use]
        z = np.array([features[i][block] for i in use + dest])
        if single and block == "geometry":
            # Label-free novelty relative to the other training cards. Exclude self.
            total = z[: len(use)].sum(0)
            distances = 1 - z @ total / len(use)
            distances[: len(use)] = 1 - (z[: len(use)] @ total - 1) / (len(use) - 1)
            z = distances[:, None]
        fit = z[: len(use)]
        keep = residual.partial_gate(X, y[use], fit)[0]
        keep &= residual.partial_gate(X[:, :3], y[use], fit)[0]
        if keep.any():
            z = ((z - fit.mean(0)) / np.maximum(fit.std(0), 1e-8))[:, keep]
            delta = residual._logistic(z[: len(use)], y[use], offset[use])
            prediction[dest] += z[len(use) :] @ delta
    return prediction[test]


def summarize(cards, folds, roots, scores, ids, *, draws=2000):
    """Within-wave, within-fit concordance. Fixed-fit paired component bootstrap."""
    import numpy as np

    pos = [i for i in ids if cards[i].answer == "great"]
    neg = set(ids) - set(pos)
    pairs = [
        (i, j)
        for i in pos
        for j in sorted(neg)
        if folds[i] == folds[j] and cards[i].wave == cards[j].wave
    ]
    record = {"n": len(ids), "great": len(pos), "comparisons": len(pairs)}
    groups = sorted({roots[i] for i in ids})
    index = {g: i for i, g in enumerate(groups)}
    if pairs:
        n = len(groups)
        m = np.random.default_rng(472).multinomial(n, [1 / n] * n, size=draws)
        weights = (
            m[:, [index[roots[i]] for i, j in pairs]]
            * m[:, [index[roots[j]] for i, j in pairs]]
        )
        totals = weights.sum(1)
        ok = totals > 0
        record["valid_draws"] = int(ok.sum())
    for name, s in scores.items():
        check(len(s) == len(cards) and all(math.isfinite(s[i]) for i in ids))
        order = sorted(ids, key=lambda i: (-s[i], i))
        c = Counter(cards[i].answer for i in order[:20])
        row = {
            "top20": {g: c[g] for g in ("great", "keep", "dull", "fix", "drop")}
            if len(ids) >= 20
            else None,
            "recall": c["great"] / len(pos) if pos and len(ids) >= 20 else None,
            "auc": None,
            "delta_ci": None,
        }
        if pairs:

            def credit(x):
                return np.array(
                    [float(x[i] > x[j]) + 0.5 * (x[i] == x[j]) for i, j in pairs]
                )

            v = credit(s)
            keep = [t for t, (_, j) in zip(v, pairs) if cards[j].answer == "keep"]
            row.update(
                auc=float(v.mean()),
                great_vs_keep=float(np.mean(keep)) if keep else None,
            )
            if ok.mean() >= 0.9:
                row["delta_ci"] = np.quantile(
                    (weights[ok] @ (v - credit(scores["baseline"]))) / totals[ok],
                    [0.025, 0.975],
                ).tolist()
        record[name] = row
    return record


def benchmark(a, files, ranker, *, single=False, extra=None):
    """Pass only training responses and wave strata to the optional pair ranker."""
    import numpy as np

    check(a.linked and not (single and extra))
    V = vectors(
        files("geometry/embeddings_index.json"),
        files.blobs["geometry/embeddings_f16.bin"],
        {k for k, r in a.atoms.items() if r["is_sealed_eval"]},
    )
    cards = sorted(
        (
            c
            for c in a.cards
            if a.development(c)
            and (
                (single and c.kind == "discover")
                or (
                    not single
                    and c.kind == "combos"
                    and c.wave in ("w4", "w5", "w9")
                    and len(c.ids) == 2
                    and len(a.components(c)) == 2
                    and None not in a.components(c)
                )
            )
        ),
        key=lambda c: (c.wave, c.entry["draft_id"]),
    )
    folds, roots = ranker.split([ranker.design(c, a) for c in cards])
    feat, base, legs = [], [], []
    for c in cards:
        meta = [a.atoms.get(k, {}) for k in c.ids]
        probs = (c.entry["p_market"],) if single else c.entry["probabilities"]
        scores = [c.forecast["utility_score"]] if single else a.components(c)
        x, y = meta[0], meta[-1]
        same = bool(
            x.get("alias_subject_id")
            and x.get("alias_subject_id") == y.get("alias_subject_id")
        )
        cross = bool(
            x.get("sem__macro_domain")
            and y.get("sem__macro_domain")
            and x["sem__macro_domain"] != y["sem__macro_domain"]
        )
        vec = [V.get(k) for k in c.ids]
        r = features(
            probs,
            [v.get("sem__unaided_prior_p") for v in meta],
            vec,
            cross=cross,
            bridge=same,
            polarity=(x.get("sem__polarity") or 0) * (y.get("sem__polarity") or 0)
            if same
            else 0,
        )
        feat.append(r)
        base.append(
            (1, max(scores))
            if single
            else (1, max(scores), min(scores), max(probs) - min(probs))
        )
        legs.append((scores, probs, vec))
    base = np.array(base, dtype=float)
    check(np.isfinite(base).all())
    y = np.array([c.answer == "great" for c in cards], dtype=float)
    blocks = ("geometry", "intuition", "uncertainty") + (() if single else ("tension",))
    models = {k: (k,) for k in blocks}
    models.update(anchor=(), combined=blocks)
    scores = {"baseline": base[:, 1], **{k: np.empty(len(y)) for k in models}}
    if extra:
        scores["contrastive"] = np.empty(len(y))
    for fold in range(5):
        test = [i for i, v in enumerate(folds) if v == fold]
        train = [i for i, v in enumerate(folds) if v != fold]
        check({roots[i] for i in train}.isdisjoint(roots[i] for i in test))
        for name, allowed in models.items():
            scores[name][test] = residualize(
                base, y, feat, train, test, allowed, single
            )
        if extra:
            scores["contrastive"][test] = extra(
                [legs[i] for i in train],
                y[train],
                [roots[i] for i in train],
                [legs[i] for i in test],
                strata=[cards[i].wave for i in train],
            )
    sets = {
        "all": list(range(len(cards))),
        "complete": [i for i, r in enumerate(feat) if set(blocks) <= r.keys()],
        "model": [i for i, c in enumerate(cards) if not c.control],
    }
    if not single:
        sets["ordinary"] = [i for i, s in enumerate(base[:, 1]) if s < 0.5]
    return {
        "coverage": {k: sum(k in r for r in feat) for k in blocks},
        **{k: summarize(cards, folds, roots, scores, v) for k, v in sets.items()},
    }


def bound_positions(observation, key, receipt_digest, frozen):
    """Bind ordered feed bytes. A position in a filtered set is not a page rank."""
    response = observation["response"]
    raw = json.dumps(response, separators=(",", ":"), ensure_ascii=False).encode()
    check(
        sha256(raw).hexdigest()
        == receipt_digest
        == key["live_feed_obs_sha256"]
        == observation["raw_sha256"]
    )
    check(observation.get("http_status", 200) == 200 and response["offset"] == 0)
    check(observation["fetched_at_utc"] == key["live_feed_fetched_at_utc"])
    check(
        0 <= (_utc(frozen) - _utc(observation["fetched_at_utc"])).total_seconds() <= 300
    )
    seen = set()
    for entry in key["entries"]:
        if entry.get("in_live_discover_top"):
            p = entry["live_feed_pos"]
            check(type(p) is int and 1 <= p <= len(response["items"]) and p not in seen)
            row = response["items"][p - 1]
            check(row["type"] == "futures" and row["data"]["id"] == entry["market_id"])
            seen.add(p)
    return len(seen)


def page_coverage(live, alt, rank):
    """Exact card coverage, distinct from a receipt for the original display."""
    first = [c for c in live if c.entry["live_feed_pos"] <= 20]
    challenge = [c for c in alt if c.entry[rank] <= 20]
    for rows, col in ((live, "live_feed_pos"), (alt, rank)):
        check(
            len({c.ids for c in rows}) == len(rows) == len({c.entry[col] for c in rows})
        )
        check(all(type(c.entry[col]) is int and c.entry[col] >= 1 for c in rows))
    return {
        "graded_page_slots": len(first),
        "graded_challenger_slots": len(challenge),
        "page_overlap": len({c.ids for c in first} & {c.ids for c in challenge}),
        "complete_lists": len(first) == len(challenge) == 20,
    }


def compare_feed(a, files):
    """Descriptive same-wave prefix comparison. No pooling across missing slots.

    Resample entire wave blocks in pairs, including both arms of each wave.
    The separate snapshot has no forecast key and is counted only.
    """
    import numpy as np

    check(a.linked)
    result = {}
    grades = ("great", "keep", "dull", "fix", "drop")

    def counts(cards):
        return [sum(c.answer == g for c in cards) for g in grades]

    blocks = []
    for w in ("w3", "w4", "w5", "w6", "w7", "w7b", "w8"):
        stem = "waves/w3_w9/" + w
        key = files(stem + "_discover_50_private_key.json")
        receipt = files(stem + "_staging_receipt.json")["hashes"]
        obs = files("discover_observations/" + w + "_live_feed_observation.json")
        source = [c for c in a.cards if c.wave == w and c.kind == "discover"]
        check(source and all(c.key_bound for c in source))
        bound = bound_positions(
            obs,
            key,
            receipt[w + "_live_feed_observation_sha256"],
            min(c.forecast["frozen_at"] for c in source),
        )
        rows = [c for c in source if a.development(c)]
        live = sorted(
            (c for c in rows if c.entry.get("in_live_discover_top")),
            key=lambda c: c.entry["live_feed_pos"],
        )
        v = "e1_v" + w[1:]
        alt = sorted(
            (c for c in rows if c.entry.get("in_" + v + "_top")),
            key=lambda c: c.entry[v + "_rank"],
        )
        n = min(len(live), len(alt), 20)
        result[w] = {
            "bound": bound,
            **page_coverage(live, alt, v + "_rank"),
            "live": counts(live),
            "challenger": counts(alt),
            "paired": n,
            "overlap": len({c.ids for c in live} & {c.ids for c in alt}),
            # No independent first-shown bindings in this export format.
            "verified_top20": None,
        }
        if n:
            blocks.append((counts(live[:n]), counts(alt[:n])))
    if blocks:
        arms = np.array(blocks)
        check(len(arms) <= 4)
        samples = arms[
            np.array(list(itertools.product(range(len(arms)), repeat=len(arms))))
        ].sum(1)
        rates = (samples[:, 1] - samples[:, 0]) / samples[:, 0].sum(1)[:, None]
        result["matched"] = {
            "counts": arms.sum(0).tolist(),
            "delta_ci": np.quantile(rates, [0.025, 0.975], axis=0).tolist(),
        }
    snap = files("discover_observations/live_discover_snapshot_20261221.json")
    result["unbound_responses"] = len(snap["responses"])
    return result
