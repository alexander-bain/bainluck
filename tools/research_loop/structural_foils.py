"""Offline, coordinate-independent structural scouting and verified compilation.

Market slots are canonical facts, never inferred from display text. Geometry
counts are diagnostic leads only. compile_pairs requires a complete history
and independent Tier 2 approvals keyed by the exact proposed pair digest.
"""

import math
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache

from . import competitive, topic_priors
from .multi_index_retrieval import population, redundant
from .schema import sha256_json
from .split_guard import subject_key, subject_keys

GENERATORS = {
    "fate_paradox": "G1_same_entity_fate",
    "probability_foil": "G5b_longshot_yardstick",
    "place_time_collision": "G2_same_city_state_bridge",
    "wallet_vs_world": "G4_cross_arena_marquee",
}
# Where the semantic extractor spells a predicate differently, list both names.
PERSONAL = {
    "engagement",
    "celebrity_engagement",
    "marriage",
    "celebrity_pregnancy",
    "personal_milestone",
}
CAREER = {
    "championship_winner",
    "sports_player_milestone",
    "award_win",
    "ceo_or_coach_exit",
    "retirement",
    "athlete_retirement",
    "company_bankruptcy_distress",
    "company_acquisition",
}
CULTURAL = {
    "album_release",
    "movie_delay",
    "movie_or_game_delay",
    "award_win",
    "box_office_milestone",
    "personal_milestone",
}
WALLET = {"consumer_price_threshold", "everyday_cost", "household_bill"}
HEADLINE = {
    "tax_or_bill_passed",
    "company_bankruptcy_distress",
    "company_acquisition",
    "ipo_listing",
    "macro_policy",
    "industry_milestone",
    "rate_decision",
}
RARE = {"religion_or_absurd_tail", "rare_event", "historic_first", "longshot_yardstick"}
# Named outcomes only. Threshold and stat-line families stay out, since their
# price depends on where the line was drawn.
MARQUEE = {
    "championship_winner",
    "award_win",
    "time_person_of_year",
    "super_bowl_halftime_performer",
    "math_conjecture_solved",
    "retirement",
    "athlete_retirement",
    "ceo_or_coach_exit",
    "company_bankruptcy_distress",
    "company_acquisition",
}
CONSEQUENTIAL = PERSONAL | CAREER | CULTURAL | HEADLINE | MARQUEE
UNRESOLVED = {"unknown", "none", "other", "unresolved"}
# Same bounds as competitive.competitive, which still decides every pair.
NEAR, TARGET, FAR = Decimal(".08"), Decimal(".19"), Decimal(".30")
LOOKS = 8
_YEAR = "(?:19|20|21)[0-9]{2}"
_DATED = re.compile(f"({_YEAR})(?:[ -]?q([1-4])|-([0-9]{{2}})(?:-([0-9]{{2}}))?)?")
_QUARTER_FIRST = re.compile(f"q([1-4])[ -]?({_YEAR})")


@lru_cache(maxsize=65536)
def _slot(value):
    """One canonical slot, or "" when missing or unresolved.

    subject_keys can add alternate spellings that are for exclusion only, so a
    positive link uses just the full identity that it starts from.
    """
    key = subject_key(value)
    return "" if key in UNRESOLVED else key


def _subjects(pop, m):
    """Resolved full identities of the primary, then of each other named subject."""
    primary, named = (names - UNRESOLVED - {""} for names in pop.subjects[m.key])
    return primary, named - primary


@lru_cache(maxsize=65536)
def _window(value):
    """(canonical window, calendar year). An unrecognized window matches itself."""
    text = value.strip().casefold()
    first = _QUARTER_FIRST.fullmatch(text)
    if first:
        return f"{first[2]}-q{first[1]}", first[2]
    dated = _DATED.fullmatch(text)
    if not dated:
        return text, None
    year, quarter, month, day = dated.groups()
    if quarter:
        return f"{year}-q{quarter}", year
    if month:
        try:
            date(int(year), int(month), int(day or 1))
        except ValueError:
            return text, None
    return text, year


def _longshot(m):
    return (m.predicate in RARE and m.price <= 0.15) or (
        m.predicate in MARQUEE and m.price <= 0.18
    )


def _roles(pop, m):
    """(family, shared tag, side). A pair needs one tag from opposite sides."""
    primary, named = _subjects(pop, m)
    for name in sorted(primary):
        yield "fate_paradox", ("same", name), 0
        yield "fate_paradox", ("named", name), 1
    for other in sorted(named):
        yield "fate_paradox", ("named", other), -1
    geo = _slot(m.geo)
    if geo and _slot(m.window):
        window, year = _window(m.window)
        yield "place_time_collision", (geo, window), 0
        if year:
            # A year contains its dates and quarters. Two dates never match here.
            side = 1 if window == year else -1
            yield "place_time_collision", (geo, "year", year), side
    if m.predicate in CULTURAL:
        yield "probability_foil", "culture", 1
    if m.predicate in WALLET:
        yield "probability_foil", "wallet", 1
    if _longshot(m):
        yield "probability_foil", "culture", -1
        # A headline beside a wallet market is already wallet_vs_world.
        if m.predicate not in HEADLINE:
            yield "probability_foil", "wallet", -1
    if m.predicate in WALLET:
        yield "wallet_vs_world", None, 1
    if m.predicate in HEADLINE:
        yield "wallet_vs_world", None, -1


def _distance(a, b):
    """Stable cosine across any joint reordering, including cancellation."""
    if not a or not b:
        return None

    def norm(v):
        return math.sqrt(math.fsum(sorted(x * x for x in v)))

    denom = norm(a) * norm(b)
    if not 0 < denom < math.inf:
        raise ValueError("invalid vector")
    dot = math.fsum(sorted(x * y for x, y in zip(a, b, strict=True)))
    return math.acos(min(1, max(-1, dot / denom))) / math.pi


def _valid(pop, a, b, family, valence):
    if (
        redundant(a, b)
        or a.event
        and a.event == b.event
        or not competitive.competitive({"p_market": a.price}, {"p_market": b.price})
    ):
        return False
    if family == "fate_paradox":
        # Two annotated outcomes must point in opposite ways, on either branch.
        signs = valence.get(a.key, 0) * valence.get(b.key, 0)
        if signs == 1:
            return False
        personal = (
            a.predicate in PERSONAL
            and b.predicate in CAREER
            or b.predicate in PERSONAL
            and a.predicate in CAREER
        )
        (who, named), (other, others) = _subjects(pop, a), _subjects(pop, b)
        linked = who & other or who & others or other & named
        # An unannotated side leaves the contrast to review, but only between
        # typed outcomes.
        typed = {a.predicate, b.predicate} <= CONSEQUENTIAL
        return bool(
            linked
            and a.predicate != b.predicate
            and (
                personal
                or (a.domain != b.domain and (signs == -1 or (signs == 0 and typed)))
            )
        )
    if pop.group[a.key] == pop.group[b.key] or (
        family != "wallet_vs_world" and a.domain == b.domain
    ):
        return False
    if family == "probability_foil":
        low, high = (a, b) if a.price < b.price else (b, a)
        return _longshot(low) and high.predicate in WALLET | CULTURAL
    return True


class _Lane:
    """Price order with jumps over runs that share one group or predicate."""

    def __init__(self, rows):
        rows.sort()
        self.prices = [price for price, _, _ in rows]
        self.kinds = [kind for _, kind, _ in rows]
        self.keys = [k for _, _, k in rows]
        n = len(rows)
        self.after, self.before = [n] * n, [-1] * n
        for i in range(1, n):
            same = self.kinds[i] == self.kinds[i - 1]
            self.before[i] = self.before[i - 1] if same else i - 1
        for i in range(n - 2, -1, -1):
            same = self.kinds[i] == self.kinds[i + 1]
            self.after[i] = self.after[i + 1] if same else i + 1

    def cursors(self, price):
        """Walk outward from the middle of each competitive price band."""
        for low, middle, high in (
            (price - FAR, price - TARGET, price - NEAR),
            (price + NEAR, price + TARGET, price + FAR),
        ):
            start = bisect_left(self.prices, low)
            stop = bisect_right(self.prices, high)
            i = bisect_left(self.prices, middle)
            yield self, i, 1, stop
            yield self, i - 1, -1, start - 1


def _probe(lanes, price, kind, limit, accept):
    """Up to limit accepted keys. First one per kind, then fill what is left.

    A run of the anchor's own kind costs one look. Limit counts accepted keys,
    never rejected neighbors, and total looks stay bounded.
    """
    seen, kept = set(), 0
    for spread in (True, False):
        used = {kind}
        queue = deque(c for lane in lanes for c in lane.cursors(price))
        for _ in range(limit * LOOKS * len(lanes)):
            if not queue or kept >= limit:
                break
            lane, i, step, end = queue.popleft()
            if i == end:
                continue
            skip = lane.kinds[i] in used
            if not skip and lane.keys[i] not in seen:
                seen.add(lane.keys[i])
                if accept(lane.keys[i]):
                    kept += 1
                    if spread:
                        used.add(lane.kinds[i])
            if skip or spread:
                i = min(end, lane.after[i]) if step > 0 else max(end, lane.before[i])
            else:
                i += step
            queue.append((lane, i, step, end))


def _lanes(m, family, number, bits):
    """Yield (lane holding m, lane to probe from m).

    Two different domain numbers differ in at least one bit, so probing the
    opposite bits reaches every other domain and never the anchor's own.
    """
    if family == "wallet_vs_world":
        yield "all", "all"
        return
    for bit in range(bits):
        value = number >> bit & 1
        yield (bit, value), (bit, 1 - value)
    if family == "fate_paradox":
        if m.predicate in PERSONAL:
            yield "personal", "career"
        if m.predicate in CAREER:
            yield "career", "personal"


def scout(pop, *, valence, probes=16):
    """O(N log N) for fixed vector width, probe cap and domain vocabulary.

    Returns unique structural leads. Each member may keep 2 * probes partners
    per role, pooled over both price directions, and both sides probe. A member
    with no more partners than that recovers all of them unless its bounded
    looks run out. A larger crowd is sampled, never searched in full. No
    coordinate projections. Order only by facts and stable keys.
    """
    if (
        type(probes) is not int
        or probes < 1
        or any(type(v) is not int or v not in (-1, 0, 1) for v in valence.values())
    ):
        raise ValueError("invalid configuration")
    members = {k: m for k, m in pop.markets.items() if pop.eligible(k)}
    domains = {d: i for i, d in enumerate(sorted({m.domain for m in members.values()}))}
    bits = max(0, len(domains) - 1).bit_length()
    rows, anchors = defaultdict(list), []
    for k, m in members.items():
        price = Decimal(str(m.price))
        for family, tag, side in _roles(pop, m):
            kind = m.predicate if family == "fate_paradox" else pop.group[k]
            lanes = list(_lanes(m, family, domains[m.domain], bits))
            for held, _ in lanes:
                rows[family, tag, side, held].append((price, kind, k))
            wanted = [(family, tag, -side, sought) for _, sought in lanes]
            anchors.append((k, family, price, kind, wanted))
    index = {token: _Lane(lane) for token, lane in rows.items()}
    found = defaultdict(set)
    for k, family, price, kind, wanted in anchors:
        lanes = [index[token] for token in wanted if token in index]

        def accept(other, k=k, family=family):
            if k == other or not _valid(
                pop, members[k], members[other], family, valence
            ):
                return False
            found[(k, other) if k < other else (other, k)].add(family)
            return True

        _probe(lanes, price, kind, 2 * probes, accept)
    return {
        keys: (
            tuple(sorted(found[keys])),
            _distance(*(pop.markets[k].vector for k in keys)),
        )
        for keys in sorted(found)
    }


@dataclass(frozen=True)
class Evidence:
    source: dict
    scope: dict
    label: str
    valence: int
    resolved: bool


def _cleared(m, e):
    source = dict(
        e.source, atom_id=m.key, life_domain=m.domain, predicate_family=m.predicate
    )
    if (
        e.resolved is not True
        or any(topic_priors.flags(e.source).values())
        or any(
            k in e.source and e.source[k] != source[k]
            for k in ("atom_id", "life_domain", "predicate_family")
        )
        or (
            m.geo
            and not subject_keys(m.geo) - {"unknown", "none", "other", "unresolved"}
        )
        or (
            m.window
            and not subject_keys(m.window) - {"unknown", "none", "other", "unresolved"}
        )
        or not all(
            isinstance(x, str)
            and x.strip() == x
            and subject_keys(x)
            and not subject_keys(x) & {"unknown", "none", "other", "unresolved"}
            for x in (
                m.entity,
                m.proposition,
                m.event,
                m.deadline_family,
                m.domain,
                m.predicate,
                e.label,
                *m.secondary,
            )
        )
    ):
        return False
    return bool(
        not any(topic_priors.flags(source).values())
        and competitive.screen_member(source, {m.key: e.scope})
        and source.get("is_arbitrary_line") in (0, False)
        and not any(
            subject_keys(x)
            & {
                "soccer",
                "esports",
                "sportsline",
                "municipal",
                "foreignlocal",
                "municipalpolitics",
                "foreignlocalpolitics",
                "stockstrike",
                "commoditymicrostrike",
                "cryptostrike",
            }
            for x in (m.domain, m.predicate, source.get("category"))
        )
    )


@dataclass(frozen=True, order=True)
class Review:
    members: tuple[str, str]
    family: str
    digest: str


def proposal(pop, keys, family, evidence):
    """Bind the ordered copy, probabilities and structural facts, not vector axes."""
    rows = []
    for k in keys:
        m = asdict(pop.markets[k])
        del m["vector"]
        rows.append((m, asdict(evidence[k])))
    return Review(tuple(keys), family, sha256_json([family, rows]))


def _compile(pop, keys, family, evidence, digest):
    from app.utils.exceptional_discover_cards import (
        compile_discover_combination_bundle,
        compile_playable_card_draft,
    )
    from app.utils.graded_card import rendered_percent

    options = [
        {"atom_id": k, "probability": pop.markets[k].price, "label": evidence[k].label}
        for k in keys
    ]
    topic = {
        "wallet_vs_world": "Economy",
        "place_time_collision": "News",
        "fate_paradox": "People",
        "probability_foil": "Culture",
    }[family]
    item = {
        "draft_id": digest[:24],
        "prompt_text": "Which is more likely?",
        "category": topic,
        "options": options,
    }
    draft = compile_playable_card_draft(item, mode="game_hidden_odds")
    reveal = compile_playable_card_draft(item, mode="discover")["card"]
    bundle = compile_discover_combination_bundle(
        {
            "story_key": digest,
            "tier2_verified": True,
            "source_generator": GENERATORS[family],
            "headline": item["prompt_text"],
            "category": item["category"],
            "members": options,
        }
    )
    for hidden, shown, member in zip(
        draft["card"]["preview_rows"],
        reveal["preview_rows"],
        bundle["members"],
        strict=True,
    ):
        if (
            hidden["percent"] is not None
            or shown["percent"] != rendered_percent(member["probability"])
            or hidden["label"] != shown["label"]
            or shown["label"] != member["label"]
        ):
            raise ValueError("inconsistent display")
    return {"draft": draft, "bundle": bundle}


def compile_pairs(
    markets, *, membership, offers, excluded, verified_aliases, evidence, approvals
):
    """An approval is an external Tier 2 review of proposal(...), never a scout hit.

    All connectors, even unreviewed ones, participate in the exclusion graph.
    Missing audience ledgers are not interchangeable with reviewed empty ledgers.
    """
    if not {*(f"w{i}" for i in range(1, 11)), "w7b"} <= offers.keys():
        raise ValueError("missing history")
    markets = tuple(markets)
    # Carry reviewed secondary links even when the connector cannot be offered.
    attached = list(membership)
    for m in markets:
        if m.key in evidence:
            cluster = competitive.cluster_key(evidence[m.key].scope)
            if cluster:
                attached.append((m.story, [cluster]))
    pop = population(
        markets,
        membership=attached,
        offers=offers,
        excluded=excluded,
        verified_aliases=verified_aliases,
    )
    unresolved = {
        pop.group[k]
        for k in pop.markets
        if k in evidence and evidence[k].resolved is not True
    }
    safe = {
        k: m
        for k, m in pop.markets.items()
        if pop.eligible(k)
        and pop.group[k] not in unresolved
        and k in evidence
        and _cleared(m, evidence[k])
    }
    # Revisit the actual reviewed edges. A bounded scout is not an
    # exhaustive set, and must never be used as an approval lookup.
    from app.utils.exceptional_discover_cards import clean_reader_option_label

    result = {}
    valence = {k: evidence[k].valence for k in safe}
    if any(type(v) is not int or v not in (-1, 0, 1) for v in valence.values()):
        raise ValueError("invalid valence")
    for review in sorted(
        r for r, v in approvals.items() if isinstance(r, Review) and v is True
    ):
        keys = review.members
        family = review.family
        a, b = keys
        if a >= b or keys in result or a not in safe or b not in safe:
            continue
        if proposal(pop, keys, family, evidence) != review:
            continue
        # Confirm complementary roles, shared index key and every veto,
        # even for a freshly signed proposal.
        roles = set(_roles(pop, safe[b]))
        if not any(
            f == family and (f, tag, -role) in roles
            for f, tag, role in _roles(pop, safe[a])
        ):
            continue
        if not _valid(pop, safe[a], safe[b], family, valence):
            continue
        same = competitive.cluster_key(evidence[a].scope) == competitive.cluster_key(
            evidence[b].scope
        )
        # Two subjects joined by a named secondary may have separate clusters.
        joined = family == "fate_paradox" and not (
            _subjects(pop, safe[a])[0] & _subjects(pop, safe[b])[0]
        )
        if same != (family == "fate_paradox") and not joined:
            continue
        # Only final reader copy can be approved. Reject changes from either
        # cleaning or truncation, including when both renderers agree.
        if any(
            clean_reader_option_label(evidence[k].label, max_len=90)
            != evidence[k].label
            for k in keys
        ):
            continue
        result[keys] = {
            **_compile(pop, keys, family, evidence, review.digest),
            "family": family,
            "distance": _distance(safe[a].vector, safe[b].vector),
        }
    return result
