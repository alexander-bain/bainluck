"""Bounded candidate generation on complete, frozen binary inventory.

Bridges are verified canonical slots, not text matches. Embedding-only hits are
scouting leads and still require factual verification before selection. The
retrieval budget is per bucket per member. It is not a universal recall promise.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal

from .split_guard import subject_key, subject_keys

UNRESOLVED = {"unknown", "none", "other", "unresolved"}


@dataclass(frozen=True)
class Market:
    key: str
    story: str
    entity: str  # disambiguated primary, not a surface name
    predicate: str
    domain: str
    price: float
    geo: str = ""
    window: str = ""
    yardstick: str = ""  # normalized exact amount + currency or cultural reference
    vector: tuple[float, ...] = ()
    secondary: tuple[str, ...] = ()
    event: str = ""
    side: str = ""
    deadline_family: str = ""
    proposition: str = ""
    implies: tuple[str, ...] = ()
    scope: str = ""
    reserved: bool = False


@dataclass(frozen=True)
class Population:
    markets: dict[str, Market]
    group: dict[str, str]
    blocked: frozenset[str]
    # Market key -> links its primary, then its secondary names, may join on.
    # Each name gives its full normalized spelling and one token per verified
    # alias set that spells it. Sets that disagree keep separate tokens. Nothing
    # here comes from the exclusion closure or its shortened spellings.
    subjects: dict[str, tuple[frozenset[str], frozenset[str]]] = field(
        default_factory=dict
    )

    def eligible(self, key):
        return self.group[key] not in self.blocked


def population(markets, *, membership, offers, excluded=(), verified_aliases=()):
    """Close the entire graph before any filtering.

    membership is a complete offline export of (story, subject aliases) including
    retired connectors. excluded includes held and prior-exposure story roots from
    offer_components. Each version of the offer ledger lists *all* stories shown
    to the target audience, including unanswered offers and uncertain audiences.
    Exact factual identity is separate from this conservative exclusion closure.
    """
    parent = {}
    tokens = {}

    def root(s):
        if not isinstance(s, str) or not s.strip():
            raise ValueError("missing story")
        parent.setdefault(s, s)
        while parent[s] != s:
            parent[s] = parent[parent[s]]
            s = parent[s]
        return s

    # A spelling may connect two verified alias sets even when the spelling
    # itself never occurs in this snapshot. Close this second graph before any
    # membership is attached. It can only exclude, never establish a bridge.
    spellings = {}

    def normalized(tag):
        spellings.setdefault(tag, tag)
        while spellings[tag] != tag:
            spellings[tag] = spellings[spellings[tag]]
            tag = spellings[tag]
        return tag

    def attach(s, names):
        root(s)
        for name in names:
            keys = subject_keys(name)
            if not keys or "unknown" in keys:
                raise ValueError("ambiguous alias")
            for tag in keys:
                u, v = root(s), root(tokens.setdefault(normalized(tag), s))
                parent[max(u, v)] = min(u, v)

    # Only confirmed same-entity alias edges can create factual links.
    # Keep normalized spellings and secondary subjects for exclusion only.
    factual = {}

    def canonical(k):
        while k in factual and factual[k] != k:
            factual[k] = factual[factual[k]]
            k = factual[k]
        return k

    for u, v in verified_aliases:
        left, right = subject_keys(u), subject_keys(v)
        if not left or not right or "unknown" in left | right:
            raise ValueError("missing canonical entity")
        tags = sorted(left | right)
        for tag in tags:
            x, y = normalized(tags[0]), normalized(tag)
            spellings[max(x, y)] = min(x, y)
        factual.setdefault(u, u)
        factual.setdefault(v, v)
        x, y = canonical(u), canonical(v)
        factual[max(x, y)] = min(x, y)
    for story, names in membership:
        attach(story, names)
    # "=" cannot occur in a normalized spelling, so a token never equals a name.
    verified = defaultdict(set)
    for name in factual:
        verified[subject_key(name)].add("=" + canonical(name))

    def identities(names):
        full = {subject_key(name) for name in names} - UNRESOLVED - {""}
        return frozenset(full.union(*(verified.get(name, ()) for name in full)))

    by_key = {}
    subjects = {}
    forbidden = set(excluded)
    for m in markets:
        if m.key in by_key or not m.key.strip() or not 0 <= m.price <= 1:
            raise ValueError("bad market")
        primary = canonical(m.entity)
        by_key[m.key] = m if m.entity == primary else replace(m, entity=primary)
        subjects[m.key] = identities([m.entity]), identities(m.secondary)
        attach(m.story, (m.entity, *m.secondary))
        if m.reserved:
            forbidden.add(m.story)
    if not {"w7", "w7b"} <= offers.keys():
        raise ValueError("incomplete offer ledger")
    for history in offers.values():
        if not isinstance(history, (tuple, list, set, frozenset)):
            raise TypeError("malformed history")
        forbidden.update(history)
    if not forbidden <= parent.keys():
        raise ValueError("unresolved history")
    return Population(
        by_key,
        {k: root(m.story) for k, m in by_key.items()},
        frozenset(map(root, forbidden)),
        subjects,
    )


def redundant(a, b):
    return bool(
        a.story == b.story
        or (a.proposition and a.proposition == b.proposition)
        or (a.proposition and a.proposition in b.implies)
        or (b.proposition and b.proposition in a.implies)
        or (a.deadline_family and a.deadline_family == b.deadline_family)
        or (a.event and a.event == b.event and a.side and b.side and a.side != b.side)
        or (a.entity == b.entity and a.predicate == b.predicate and a.scope == b.scope)
    )


def learn_band(training):
    """Pick the fixed-width angular band with largest smoothed development lift.

    Input is (normalized angular distance, binary Great). Never use eval labels.
    """
    rows = list(training)
    if not rows or any(not 0 <= d <= 1 or type(y) is not bool for d, y in rows):
        raise ValueError("need training distances and labels")
    base = (1 + sum(y for _, y in rows)) / (2 + len(rows))
    options = []
    for i in range(9):
        lo, hi = i / 10, (i + 2) / 10
        vals = [y for d, y in rows if lo <= d <= hi]
        if vals:
            odds = (sum(vals) + base * 8) / (len(vals) + 8)
            options.append((-odds, lo, hi))
    return min(options)[1:]


def _keys(m):
    yield "entity", m.entity
    if m.geo and m.window:
        yield "geo_calendar", (m.geo, m.window)
    if m.predicate:
        yield "predicate", m.predicate
    if m.yardstick:
        yield "yardstick", m.yardstick


def retrieve(pop, *, band, probes=4):
    """Build linear hash indexes, sort once per bucket, make bounded probes.

    For fixed embedding width and probe count the cost is O(N log N) with
    O(N) output. Three angular projections generate cross-domain candidates.
    Exact cosine checks discard projection collisions. No E1 threshold.
    """
    lo, hi = band
    if not 0 <= lo < hi <= 1 or type(probes) is not int or probes < 1:
        raise ValueError("invalid retrieval configuration")
    buckets = defaultdict(list)
    angles = defaultdict(list)
    phases = []
    vectors = {}
    prices = {}
    width = None
    for k, m in pop.markets.items():
        if not pop.eligible(k):
            continue
        prices[k] = Decimal(str(m.price))
        for token in _keys(m):
            buckets[token].append((m.price, k))
        if m.vector:
            norm = math.hypot(*m.vector)
            if width is None:
                width = len(m.vector)
            if len(m.vector) != width or width < 2 or not 0 < norm < math.inf:
                raise ValueError("invalid embedding")
            v = tuple(x / norm for x in m.vector)
            vectors[k] = v
            for axis in range(0, min(6, width - 1), 2):
                if v[axis] or v[axis + 1]:
                    angles[axis].append((math.atan2(v[axis + 1], v[axis]), k))
            # Relative angle between two views is unchanged by a common
            # rotation, even far from the band center. This additional probe
            # targets coherent shifts. It is coordinate dependent, like LSH.
            if width >= 4 and (v[0] or v[1]) and (v[2] or v[3]):
                phase = (math.atan2(v[1], v[0]) - math.atan2(v[3], v[2])) % math.tau
                phases.append((phase, k))
    found = defaultdict(set)
    lower, upper = Decimal(".08"), Decimal(".30")

    def emit(u, v, channel):
        if u == v or not lower <= abs(prices[u] - prices[v]) <= upper:
            return
        a, b = pop.markets[u], pop.markets[v]
        if redundant(a, b):
            return
        if channel == "band":
            if a.domain == b.domain:
                return
            dot = math.fsum(x * y for x, y in zip(vectors[u], vectors[v], strict=True))
            if not lo <= math.acos(min(1, max(-1, dot))) / math.pi <= hi:
                return
        found[(u, v) if u < v else (v, u)].add(channel)

    for (channel, _), bucket in buckets.items():
        if len(bucket) < 2:
            continue
        bucket.sort()
        for price, k in bucket:
            # Each leg seeks the competitive midpoint in both directions.
            for target in (price - 0.19, price + 0.19):
                if target < -0.11 or target > 1.11:
                    continue
                j = bisect_left(bucket, (target, k))
                start = max(0, min(j - probes // 2, len(bucket) - probes))
                for _, other in bucket[start : start + probes]:
                    emit(k, other, channel)
    offset = math.pi * (lo + hi) / 2
    for ring in angles.values():
        ring.sort()
        for theta, k in ring:
            for target in (theta - offset, theta + offset):
                phi = (target + math.pi) % math.tau - math.pi
                j = bisect_left(ring, (phi, k))
                for t in range(
                    j - probes // 2, j - probes // 2 + min(probes, len(ring))
                ):
                    emit(k, ring[t % len(ring)][1], "band")
    phases.sort()
    for i, (_, k) in enumerate(phases):
        for j in range(1, min(probes + 1, len(phases))):
            emit(k, phases[(i + j) % len(phases)][1], "band")
    return {pair: tuple(sorted(found[pair])) for pair in sorted(found)}
