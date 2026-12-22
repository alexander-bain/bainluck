"""Offline, coordinate-independent structural scouting and verified compilation.

Market slots are canonical facts, never inferred from display text. Geometry
counts are diagnostic leads only. compile_pairs requires a complete history
and independent Tier 2 approvals keyed by the exact proposed pair digest.
"""

import math
from bisect import bisect_left
from collections import defaultdict
from dataclasses import asdict, dataclass

from . import competitive, topic_priors
from .multi_index_retrieval import population, redundant
from .schema import sha256_json
from .split_guard import subject_keys

GENERATORS = {
    "fate_paradox": "G1_same_entity_fate",
    "probability_foil": "G5b_longshot_yardstick",
    "place_time_collision": "G2_same_city_state_bridge",
    "wallet_vs_world": "G4_cross_arena_marquee",
}
PERSONAL = {"engagement", "marriage", "celebrity_pregnancy", "personal_milestone"}
CAREER = {
    "championship_winner",
    "sports_player_milestone",
    "award_win",
    "ceo_or_coach_exit",
    "retirement",
    "company_bankruptcy_distress",
    "company_acquisition",
}
CULTURAL = {
    "album_release",
    "movie_delay",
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


def _roles(m):
    yield "fate_paradox", m.entity, 0
    if m.geo and m.window:
        yield "place_time_collision", (m.geo, m.window), 0
    if m.predicate in WALLET | CULTURAL:
        yield "probability_foil", None, 1
    if m.predicate in RARE and m.price <= 0.15:
        yield "probability_foil", None, -1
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
        personal = (
            a.predicate in PERSONAL
            and b.predicate in CAREER
            or b.predicate in PERSONAL
            and a.predicate in CAREER
        )
        return (
            a.entity == b.entity
            and a.predicate != b.predicate
            and (
                personal
                or (
                    a.domain != b.domain
                    and valence.get(a.key, 0) * valence.get(b.key, 0) == -1
                )
            )
        )
    if pop.group[a.key] == pop.group[b.key] or (
        family != "wallet_vs_world" and a.domain == b.domain
    ):
        return False
    if family == "probability_foil":
        return (a.price if a.predicate in RARE else b.price) == min(a.price, b.price)
    return True


def scout(pop, *, valence, probes=16):
    """O(N log N) for fixed vector width and probe cap. No coordinate projections.

    Returns unique structural leads. In a crowded index, bound work in both
    price directions per role. Order only by facts and stable keys.
    """
    if (
        type(probes) is not int
        or probes < 1
        or any(type(v) is not int or v not in (-1, 0, 1) for v in valence.values())
    ):
        raise ValueError("invalid configuration")
    buckets = defaultdict(list)
    for k, m in pop.markets.items():
        if pop.eligible(k):
            for token in _roles(m):
                buckets[token].append((m.price, k))
    for bucket in buckets.values():
        bucket.sort()
    found = defaultdict(set)
    for (family, tag, role), bucket in buckets.items():
        if role < 0:
            continue
        other = buckets.get((family, tag, -role))
        if not other:
            continue
        for price, k in bucket:
            for target in (price - 0.19, price + 0.19):
                i = bisect_left(other, (target, k))
                start = max(0, min(len(other) - probes, i - probes // 2))
                for _, l in other[start : start + probes]:
                    if k != l and _valid(
                        pop, pop.markets[k], pop.markets[l], family, valence
                    ):
                        found[tuple(sorted((k, l)))].add(family)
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
        roles = set(_roles(safe[b]))
        if not any(
            f == family and (f, tag, -role) in roles for f, tag, role in _roles(safe[a])
        ):
            continue
        if not _valid(pop, safe[a], safe[b], family, valence):
            continue
        same = competitive.cluster_key(evidence[a].scope) == competitive.cluster_key(
            evidence[b].scope
        )
        if same != (family == "fate_paradox"):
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
