"""Offline six-family inventory pressure and exact packing. No serving path.

Use one common as-of timestamp, UTC with an explicit offset. Event linkage
and mutual exclusivity are veto evidence. Neither can prove the absence of
a scheduled game. Counts are upper bounds until current history, clearance,
fact links, trap checks, eligibility, forecasts and copy have been verified.
"""

import math
import unicodedata
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from itertools import combinations

from .competitive import competitive
from .grade_checks import _utc
from .split_guard import subject_keys
from .topic_priors import flags

CALIBRATION_TWIN = "equal_odds_calibration_twin"
FAMILIES = (
    "fate_paradox",
    "place_time_collision",
    "rivalry_torch_pass",
    "wallet_vs_world",
    CALIBRATION_TWIN,
    "causal_domino_non_monotone",
)
PEERS = {
    "sports_player_milestone",
    "award_win",
    "athlete_retirement",
    "company_acquisition",
    "album_release",
    "celebrity_engagement",
    "ceo_or_coach_exit",
    "movie_or_game_delay",
    "tax_or_bill_passed",
    "ipo_listing",
}
WALLET = {"consumer_price_threshold", "consumer_price", "ticket_price"}
VALENCE = {
    "award_win": 1,
    "company_acquisition": 1,
    "ipo_listing": 1,
    "ceo_or_coach_exit": -1,
    "movie_or_game_delay": -1,
    "athlete_retirement": -1,
}


def token(x):
    v = " ".join(unicodedata.normalize("NFKC", str(x or "")).casefold().split())
    return "" if v in {"none", "unknown", "n/a", "other", "null"} else v


def competitive_trial_pair(family, left, right):
    """Calibration inventory and competitive trials have disjoint spreads."""
    return (
        isinstance(family, str)
        and bool(token(family))
        and token(family) != CALIBRATION_TWIN
        and competitive({"p_market": left}, {"p_market": right})
    )


@dataclass(frozen=True, repr=False)
class Market:
    key: str
    group: str
    subject: str
    event: str
    proposition: str
    entailment: str
    domain: str
    predicate: str
    probability: float
    geo: str = ""
    window: str = ""
    theme: str = ""
    quality: float = 0.0
    polarity: int = 0
    unit: str = ""


def distinct(a, b):
    if subject_keys(a.subject) & subject_keys(b.subject):
        return False
    return all(
        token(getattr(a, k))
        and token(getattr(b, k))
        and token(getattr(a, k)) != token(getattr(b, k))
        for k in ("key", "group", "subject", "event", "proposition", "entailment")
    )


def families(a, b, *, links=frozenset()) -> tuple[str, ...]:
    """Collect all eligible families in priority order for a single packed edge."""
    return tuple(_matches(a, b, links))


def _matches(a, b, links):
    if not distinct(a, b) or not all(
        token(x.domain)
        and token(x.predicate)
        and type(x.probability) in (int, float)
        and 0 <= x.probability <= 1
        for x in (a, b)
    ):
        return
    cross = a.domain != b.domain
    gap = abs(Decimal(str(a.probability)) - Decimal(str(b.probability)))
    if gap <= Decimal(".04") and cross:
        yield CALIBRATION_TWIN
        return
    if not Decimal(".08") <= gap <= Decimal(".30"):
        return

    def shared(k):
        return token(getattr(a, k)) and token(getattr(a, k)) == token(getattr(b, k))

    if shared("theme") and a.predicate != b.predicate and a.polarity * b.polarity < 0:
        yield FAMILIES[0]
    if cross and shared("geo") and shared("window"):
        yield FAMILIES[1]
    if (
        shared("theme")
        and a.domain == b.domain
        and a.predicate == b.predicate
        and a.predicate in PEERS
    ):
        yield FAMILIES[2]
    if (
        cross
        and ((a.predicate in WALLET) != (b.predicate in WALLET))
        and shared("unit")
    ):
        yield FAMILIES[3]
    # Only externally verified non-entailing relations, never inferred from wording.
    if frozenset((a.key, b.key)) in links:
        yield FAMILIES[5]


def lineups(markets, *, safe):
    """Three vetted peers. Every two-leg projection must independently clear."""
    pools = defaultdict(list)
    for x in sorted(markets, key=lambda a: a.key):
        if x.predicate in PEERS and token(x.theme) and 3 <= x.quality <= 4:
            pools[x.domain, x.predicate, token(x.theme)].append(x)
    for pool in pools.values():
        for trio in combinations(pool, 3):
            if all(
                FAMILIES[2] in families(a, b) and safe(a, b) is True
                for a, b in combinations(trio, 2)
            ):
                yield trio


def pack(markets, *, safe, links=frozenset()):
    """Exact cardinality first, stable family and edge priority second."""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import csc_matrix

    items = sorted(markets, key=lambda x: x.key)
    if len({token(x.key) for x in items}) != len(items):
        raise ValueError("duplicate inventory")
    edges = []
    for a, b in combinations(items, 2):
        kinds = families(a, b, links=links)
        if kinds and safe(a, b) is True:
            edges.append((kinds[0], a, b))
    if not edges:
        return [], Counter()
    groups = {g: i for i, g in enumerate(sorted({token(x.group) for x in items}))}
    row, col, val = [], [], []
    n = len(edges)
    for j, (f, a, b) in enumerate(edges):
        row.extend([groups[token(a.group)], groups[token(b.group)], len(groups)])
        col.extend([j] * 3)
        val.extend([1, 1, 3 if f == FAMILIES[3] else -2])
    matrix = csc_matrix((val, (row, col)))
    cap = np.r_[np.ones(len(groups)), 0]
    solution = milp(
        -np.ones(n) + np.arange(n) / (n * n + 1),
        integrality=1,
        bounds=Bounds(0, 1),
        constraints=LinearConstraint(matrix, -np.inf, cap),
        options={"mip_rel_gap": 0.0},
    )
    if not solution.success or np.any(matrix @ np.rint(solution.x) > cap):
        raise ValueError("packing not certified")
    return [edges[j] for j in np.flatnonzero(solution.x > 0.5)], Counter(
        f for f, a, b in edges
    )


def eligible_clock(c, as_of, through):
    if not c.get("volume_updated_at") or not c.get("resolution_date"):
        return False
    return (
        timedelta(0) <= as_of - _utc(c["volume_updated_at"]) <= timedelta(days=1)
        and _utc(c["resolution_date"]) > through >= as_of
    )


def projection(a, files, *, stamp, through):
    """Return private candidates separately from publishable supply counts."""
    clock, end = _utc(stamp), _utc(through)
    clears = files("fresh_pools_and_clearance/dec19_market_clearance.jsonl")
    lookup = {v["market_id"]: v for v in clears}
    if not a.linked or len(lookup) != len(clears) or end < clock:
        raise ValueError("invalid clearance scope")
    graph = deepcopy(a.groups)
    rows = list(a.atoms.values())
    for x in rows:
        graph.join(
            [("atom", x["atom_id"])]
            + [
                ("entity", token(x.get(k)))
                for k in (
                    "sem__primary_entity",
                    "sem__secondary_entity",
                    "alias_subject_id",
                )
                if token(x.get(k))
            ]
        )

    # Quarantine alternate spellings across every connector, including
    # exposure-only rows. These tags never confer a positive thematic link.
    for identity in list(graph.parent):
        if identity[0] == "entity" and token(identity[1]):
            graph.join(
                [identity]
                + [("deny_alias", alias) for alias in subject_keys(identity[1])]
            )

    def group(x):
        return graph.find(("atom", x["atom_id"]))

    def clear(x):
        return lookup.get(x.get("market_id"), {})

    def match(x):
        c = clear(x)
        return bool(
            c
            and x.get("external_id")
            and c.get("market_external_id") == x["external_id"]
            and c.get("source") == x.get("source")
            and c.get("status") == "open"
            and c.get("mutually_exclusive") in ("t", "f")
        )

    excluded = {graph.find(k) for k in a.seen | a.reserved}
    excluded.update(group(x) for x in rows if x.get("is_sealed_eval") != 0)
    active = {
        group(x)
        for x in rows
        if x.get("event_linked") != 0
        or clear(x).get("event_linked") != 0
        or x.get("active_game", False) is not False
    }
    measures = {"snapshot": len(rows), "clearance_rows": len(clears)}

    def structural(x):
        tags = {k.removeprefix("sem__"): v for k, v in x.items()}
        bad = flags(tags)
        return (
            not any(
                bad[k]
                for k in (
                    "esports",
                    "state_city_politics",
                    "foreign_politics",
                    "commodity_crypto_stock",
                )
            )
            and x.get("category") not in {"game_prop", "geopolitics"}
            and x.get("sem__predicate_family") != "city_snow_or_temp"
        )

    for name, gate in (
        (
            "binary",
            lambda x: (
                x["atom_kind"] == "binary_market"
                and x.get("book_valid") == 1
                and x.get("taste_valid") == 1
                and type(x.get("p_market")) in (int, float)
                and 0 <= x["p_market"] <= 1
            ),
        ),
        ("known_exclusions", lambda x: group(x) not in excluded),
        ("matched", match),
        ("event_clear", lambda x: group(x) not in active),
        (
            "volume",
            lambda x: (
                not x.get("is_crypto")
                and 0 < (clear(x).get("volume_24h") or 0) < math.inf
            ),
        ),
        ("clock", lambda x: eligible_clock(clear(x), clock, end)),
        ("scope", structural),
        (
            "framed",
            lambda x: (
                x.get("sem__predicate_family")
                and x.get("sem__macro_domain")
                and not x.get("sem__is_arbitrary_line")
            ),
        ),
        (
            "subjects",
            lambda x: (
                all(
                    token(x.get(k))
                    for k in (
                        "parent_group_id",
                        "entailment_group_id",
                        "twin_equivalence_id",
                    )
                )
                and token(x.get("alias_subject_id") or x.get("sem__primary_entity"))
            ),
        ),
    ):
        rows = [x for x in rows if gate(x)]
        measures[name] = len(rows)
        measures[name + "_groups"] = len({group(x) for x in rows})
    out = []
    for x in rows:
        family = token(x["sem__predicate_family"])
        out.append(
            Market(
                x["atom_id"],
                repr(group(x)),
                token(x.get("alias_subject_id") or x.get("sem__primary_entity")),
                x["parent_group_id"],
                x["twin_equivalence_id"],
                x["entailment_group_id"],
                token(x["sem__macro_domain"]),
                family,
                x["p_market"],
                token(x.get("sem__geo_state") or x.get("sem__geo_anchor")),
                _utc(clear(x)["resolution_date"]).strftime("%Y-%m"),
                token(x.get("sem__life_domain")),
                x.get("sem__familiarity_score") or 0,
                VALENCE.get(family, 0),
                token(x.get("sem__salient_unit")),
            )
        )
    return out, measures


def audit(a, files, *, stamp, through):
    # Shadow only. Partitioning by canonical group already excludes known
    # implication, alternate-outcome, exposure and shared-event families.
    pool, funnel = projection(a, files, stamp=stamp, through=through)
    selected, edges = pack(pool, safe=distinct)
    by = Counter(f for f, x, y in selected)
    return {
        "funnel": funnel,
        "families": {f: {"edges": edges[f], "packed": by[f]} for f in FAMILIES},
        "lineups": sum(1 for _ in lineups(pool, safe=distinct)),
        "packed": len(selected),
        "history_complete": a.warehouse["comparison_history"]["complete"],
        "verified_active_game_roster": False,
        "certified": 0,
    }
