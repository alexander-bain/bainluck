"""Shadow only. Home-win readings, one consensus per source, no live switches.

Scoring uses realized lead time. Training and prediction may only use the
schedule known at the forecast cutoff. Each window locks the fitted model,
then validates on new event clusters before shadowing a still later period.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType, SimpleNamespace
from typing import TypedDict

from app.utils.aggregation import (
    SOURCE_WEIGHTS,
    _live_base_weight,
    compute_aggregate_probability_tiered,
    loaded_price_admission_kickoff,
    parse_source_entry,
    stored_price_read,
    witnessed_pregame_price_sources,
)

BASIS = "home_win_in_force"
FLOOR = 50
HORIZONS = ("30d+", "7–30d", "1–7d", "6–24h", "<6h", "in_play")


def _clock(t):
    if not isinstance(t, datetime) or t.utcoffset() is None:
        raise ValueError("timezone required")
    return t.timestamp()


def _prob(p):
    if type(p) not in (float, int) or not 0 <= p <= 1:
        raise ValueError("invalid probability")
    return p


def _horizon(hours, live):
    if type(live) is not bool:
        raise ValueError("unknown phase")
    if live:
        return "in_play"
    if hours <= 0:
        raise ValueError("nonpositive lead")
    return HORIZONS[sum(hours < h for h in (720, 168, 24, 6))]


def _loss(p, y):
    return ((p - y) ** 2, -math.log(max(1e-15, p if y else 1 - p)))


@dataclass(frozen=True)
class Reading:
    event: str
    observed_at: datetime
    settled_at: datetime
    probability: float
    won: int
    live: bool
    price_basis: str


class HorizonCell(TypedDict):
    n: int
    status: str
    actual: float | None
    avg_prob: float | None
    brier: float | None
    log_loss: float | None


def _truth(y):
    if type(y) is not int or y not in (0, 1):
        raise ValueError("binary outcome required")


def by_horizon(readings, *, price_basis, pregame_four=False):
    """One line for a response builder: payload.update(by_horizon(...)).

    Pass a single, already-admitted price population. Never infer a price
    timestamp from an event update. Repeated event/horizon rows are errors.
    """
    if not isinstance(price_basis, str) or not price_basis.strip():
        raise ValueError("explicit price basis required")
    cells = defaultdict(dict)
    truth = {}
    for r in readings:
        dt = _clock(r.settled_at) - _clock(r.observed_at)
        _truth(r.won)
        if not r.event or r.price_basis != price_basis or dt <= 0:
            raise ValueError("unknown event, mixed basis or lookahead")
        key = _horizon(dt / 3600, r.live)
        if pregame_four:
            if r.live:
                raise ValueError("a live price is not pregame")
            if dt < 86400:
                key = "<24h"
        fact = (r.won, _clock(r.settled_at))
        if truth.setdefault(r.event, fact) != fact or r.event in cells[key]:
            raise ValueError("duplicate or conflicting outcome")
        cells[key][r.event] = (
            _prob(r.probability),
            r.won,
            *_loss(r.probability, r.won),
        )
    out: dict[str, HorizonCell] = {}
    keys = (*HORIZONS[:3], "<24h") if pregame_four else HORIZONS
    for key in keys:
        values = cells[key].values()
        n = len(values)
        stats = (
            [math.fsum(col) / n for col in zip(*values)] if n >= FLOOR else [None] * 4
        )
        out[key] = {
            "n": n,
            "status": "reported" if n >= FLOOR else "withheld_low_n",
            "avg_prob": stats[0],
            "actual": stats[1],
            "brier": stats[2],
            "log_loss": stats[3],
        }
    return {"by_horizon": {"price_basis": price_basis, "cells": out}}


@dataclass(frozen=True)
class Quote:
    source: str
    probability: float
    observed_at: datetime
    recorded_at: datetime
    books: int
    reconstructed_at: datetime | None = None
    # Original stamped source entry, including any refusal or price basis.
    entry: dict | None = None


@dataclass(frozen=True)
class Snapshot:
    event: str
    cluster: str
    category: str
    as_of: datetime
    scheduled_result: datetime | None
    live: bool
    quotes: tuple[Quote, ...]
    price_basis: str
    commence_time: datetime | None = None
    commence_time_source: str | None = None
    event_tags: tuple[str, ...] = ()
    # Publication revisions freeze phase but do not freeze a scheduled result.
    phase_only: bool = False


@dataclass(frozen=True)
class Settled:
    snapshot: Snapshot
    settled_at: datetime
    won: int


def _logit(p):
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def _features(s):
    """Use the actual admission, live decay, source cap and divergence rules."""
    if s.price_basis != BASIS or not all(
        isinstance(k, str) and k.strip() for k in (s.category, s.event, s.cluster)
    ):
        raise ValueError("missing context or price basis")
    t = _clock(s.as_of)
    if s.phase_only:
        if s.live is not False or s.scheduled_result is not None:
            raise ValueError("phase-only requires a pregame quote without a schedule")
        h = "pregame"
    else:
        h = _horizon((_clock(s.scheduled_result) - t) / 3600, s.live)
    bag = {}
    context = {}
    for q in s.quotes:
        if (
            q.source not in SOURCE_WEIGHTS
            or q.source == "final_result"
            or q.source in bag
        ):
            raise ValueError("unknown, outcome or duplicate source")
        if type(q.books) is not int or q.books < 0:
            raise ValueError("invalid book count")
        a, b = _clock(q.observed_at), _clock(q.recorded_at)
        c = _clock(q.reconstructed_at) if q.reconstructed_at is not None else b
        if not a <= b <= c <= t:
            raise ValueError("future or inverted source clock")
        age = t - a
        context[q.source] = (
            "fast" if age <= 60 else "recent" if age <= 900 else "stale",
            "deep" if q.books >= 5 else "thin" if q.books else "unknown",
        )
        price = _prob(q.probability)
        if q.entry is None and not s.live:
            bag[q.source] = {"value": price, "updated_at": q.observed_at.isoformat()}
            continue
        if not q.entry or not isinstance(q.entry, dict):
            raise ValueError("missing stored price")
        value, updated = parse_source_entry(q.entry)
        bound = stored_price_read(q.entry, price)
        if (
            value != price
            or updated is None
            or not a <= _clock(updated) <= t
            or bound is None
            or _clock(datetime.fromisoformat(bound["observed_at"])) != a
        ):
            raise ValueError("unbound source or invalid update clock")
        bag[q.source] = dict(q.entry)
    status = "live" if s.live else "scheduled"
    event = SimpleNamespace(
        status=status,
        commence_time=s.commence_time,
        commence_time_source=s.commence_time_source,
        event_tags=list(s.event_tags),
        win_probability_sources=dict(sorted(bag.items())),
        espn_win_prob_home=None,
        opening_home_probability=None,
    )
    if s.live:
        if loaded_price_admission_kickoff(event) is None or _clock(s.commence_time) > t:
            raise ValueError("unproven live kickoff")
        # Apply the production refusal at the snapshot clock, even when
        # replaying a fixture whose dates are ahead of the machine clock.
        for source in witnessed_pregame_price_sources(event, now=s.as_of):
            del event.win_probability_sources[source]
    selected = []
    prior, _ = compute_aggregate_probability_tiered(
        event, status, source_inputs=selected
    )
    if prior is None or not selected:
        raise ValueError("no admissible baseline")
    admitted = dict(sorted(selected))
    cell = (h, s.category, tuple((k, *context[k]) for k in admitted))
    base = {
        k: (_live_base_weight(k) if s.live else SOURCE_WEIGHTS[k]) for k in admitted
    }
    # Penalize deviations from the ratified log pool, with progressively
    # stronger shrinkage on finer interactions. Shared slope = extremization.
    x = defaultdict(float)
    for k, p in admitted.items():
        z = _logit(p) * base[k] / sum(base.values())
        age, depth = context[k]
        x[("slope",)] += z
        for key, scale in (
            ((k,), 1),
            ((k, h), 0.8),
            ((k, age), 1),
            ((k, depth), 0.8),
            ((k, s.category), 0.6),
            ((k, h, age, depth, s.category), 0.45),
        ):
            x[("source", *key)] += z * scale
    return cell, prior, admitted, dict(x)


def _predict(x, w):
    z = x[("slope",)] + math.fsum(a * w.get(k, 0) for k, a in x.items())
    return 1 / (1 + math.exp(-max(-32, min(32, z))))


def _fit(rows):
    # Full batch convex logistic ridge. The trace bounds the Hessian norm.
    w = {}
    ridge = 2.0
    step = 1 / (ridge + 0.25 * sum(a * a for x, y in rows for a in x.values()))
    for _ in range(100):
        grad = defaultdict(float)
        for x, y in rows:
            error = _predict(x, w) - y
            for k, a in x.items():
                grad[k] += error * a
        w = {k: w.get(k, 0) * (1 - step * ridge) - step * v for k, v in grad.items()}
    return w


def _gate(rows):
    """Paired event-cluster percentile intervals against every admitted arm.

    The best arm can differ by metric. Requiring every bound avoids choosing
    the easier standalone after observing the validation outcomes.
    """
    blocks = defaultdict(list)
    for cluster, deltas in rows:
        blocks[cluster].append(deltas)
    result = {
        "events": len(rows),
        "blocks": len(blocks),
        "pass": False,
        "intervals": {},
    }
    if min(len(rows), len(blocks)) < FLOOR:
        return result
    keys = sorted(rows[0][1])
    # Pre-sum blocks, keep event denominators even for unequal cluster sizes.
    sums = [
        (len(b), [math.fsum(d[k] for d in b) for k in keys])
        for _, b in sorted(blocks.items())
    ]
    rng = random.Random(11850)
    draws = [[] for _ in keys]
    for _ in range(1000):
        sample = rng.choices(sums, k=len(sums))
        n = sum(a for a, _ in sample)
        for dst, col in zip(draws, zip(*(v for _, v in sample)), strict=True):
            dst.append(math.fsum(col) / n)
    for k, d in zip(keys, draws, strict=True):
        d.sort()
        result["intervals"][k] = (d[24], d[975])
    result["pass"] = bool(keys) and all(d[1] < 0 for d in result["intervals"].values())
    return result


@dataclass(frozen=True)
class Study:
    weights: Mapping
    validation: Mapping
    available_at: datetime
    clusters: frozenset
    events: frozenset
    passed: frozenset

    def shadow(self, snapshot):
        if (
            _clock(snapshot.as_of) < _clock(self.available_at)
            or snapshot.cluster in self.clusters
            or snapshot.event in self.events
        ):
            raise ValueError("non-forward prediction")
        cell, prior, sources, x = _features(snapshot)
        eligible = len(sources) > 1 and cell in self.passed
        return {
            "heuristic": prior,
            "shadow": _predict(x, self.weights) if eligible else prior,
            "eligible": eligible,
        }


def fit_shadow(history, *, fit_until, validate_until):
    """Expanding history, purged validation. Only pass known settlements.

    One locked observation per event. Drop a cluster crossing the training
    boundary from validation. Require fresh clusters again at prediction.
    """
    history = list(history)
    lo, hi = _clock(fit_until), _clock(validate_until)
    if lo >= hi:
        raise ValueError("empty window")
    train = []
    valid = []
    events = set()
    clusters = set()
    for row in sorted(
        history, key=lambda r: (_clock(r.snapshot.as_of), r.snapshot.event)
    ):
        s = row.snapshot
        t, settled = _clock(s.as_of), _clock(row.settled_at)
        _truth(row.won)
        if not t < settled < hi or s.event in events:
            raise ValueError("lookahead or repeated event")
        events.add(s.event)
        features = _features(s)
        if settled < lo:
            clusters.add(s.cluster)
            if len(features[2]) > 1:
                train.append((features[3], row.won))
        elif t >= lo:
            valid.append((s.cluster, features, row.won))
    weights = _fit(train)
    cells = defaultdict(list)
    for cluster, (cell, p, sources, x), y in valid:
        if cluster in clusters or len(sources) < 2:
            continue
        actual = _loss(_predict(x, weights), y)
        delta = {
            k + "." + name: actual[i] - v
            for k, q in {"heuristic": p, **sources}.items()
            for i, (name, v) in enumerate(
                zip(("brier", "log_loss"), _loss(q, y), strict=True)
            )
        }
        cells[cell].append((cluster, delta))
    results = {k: _gate(rows) for k, rows in cells.items()}
    if not train:
        for cell_result in results.values():
            cell_result["pass"] = False
    passed = frozenset(k for k, v in results.items() if v["pass"])
    return Study(
        MappingProxyType(weights),
        MappingProxyType(results),
        validate_until,
        frozenset(r.snapshot.cluster for r in history),
        frozenset(events),
        passed,
    )


def walk_forward(rows, windows):
    """Each (fit, validation, test end) triple timestamps a distinct future test."""
    rows = list(rows)
    if len({r.snapshot.event for r in rows}) != len(rows):
        raise ValueError("repeated event")
    for row in rows:
        _truth(row.won)
        if _clock(row.snapshot.as_of) >= _clock(row.settled_at):
            raise ValueError("lookahead")
        _features(row.snapshot)
    last = previous_fit = -math.inf
    result = []
    for fit, cut, end in windows:
        if _clock(fit) <= previous_fit or not last <= _clock(cut) < _clock(end):
            raise ValueError("overlapping forward windows")
        last, previous_fit = _clock(end), _clock(fit)
        study = fit_shadow(
            [r for r in rows if _clock(r.settled_at) < _clock(cut)],
            fit_until=fit,
            validate_until=cut,
        )
        test = []
        for r in sorted(rows, key=lambda r: r.snapshot.event):
            t = _clock(r.snapshot.as_of)
            if _clock(cut) <= t < _clock(end):
                if r.snapshot.cluster in study.clusters:
                    continue
                out = study.shadow(r.snapshot)
                test.append((out, r.won))
        result.append((study, test))
    return result
