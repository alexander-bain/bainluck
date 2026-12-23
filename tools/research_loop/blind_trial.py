"""Offline changed-slot trial. Inputs and outputs belong outside git.

Supply a wave_integrity export with independently pinned pre-offer facts.
Each forecast carries panel, audience digest, frozen timestamp, approved copy,
utility weight, pair clearance and chance under a specified alternative.
Markets carry canonical predicate, event, proposition, deadline, price, domain
and reviewed option label. See the in-memory fixture for the interchange shape.

compile_trial returns blind cards and a separate private replay manifest.
Retain the original input and both pins independently. No delivery mechanism.
Power assumes independent outcomes and the stated alternative. The primary
endpoint is the mean difference in Great counts over six local lists of 20 by default. Opt in to seven with panels=7.
That design also requires frozen topic and bridge_family tags on changed slots.
The seven-panel private manifest binds each selected member's story and price
for an independent check at handoff. Neither value is added to the blind face.
"""

import itertools
import math
import random
from collections import Counter, defaultdict
from dataclasses import asdict

from . import joint_slate_optimizer as allocator
from . import power_and_ipw as power
from . import wave_integrity as integrity
from .archetype_expansion import competitive_trial_pair
from .competitive import competitive
from .eval_harness import _stratified_discordance
from .grade_checks import _utc
from .multi_index_retrieval import Market, population
from .schema import sha256_json

VERSIONS = {*(f"w{i}" for i in range(1, 11)), "w7b"}
PANELS = 6
UNION = 25
SAMPLE = 15


def _size(n):
    if type(n) is not int or n not in (6, 7):
        raise ValueError("unsupported panel count")
    return n


def readiness(counts, versions, *, panels=PANELS):
    if len(counts) != _size(panels) or any(type(x) is not int or x < 0 for x in counts):
        raise ValueError("invalid supply")
    return {
        "certified": False,
        "missing_history": len(VERSIONS - set(versions)),
        "missing_union": sum(max(0, UNION - n) for n in counts),
        "missing_draw": sum(
            max(0, draw - n)
            for draw, n in zip(
                ([SAMPLE] * 6 if panels == 6 else [12] + [13] * 6),
                sorted(counts),
                strict=True,
            )
        ),
    }


def _market(a):
    return Market(
        a["key"],
        a["story"],
        a["primary"],
        a["predicate"],
        a["domain"],
        a["price"],
        secondary=tuple(a["secondary"]),
        reserved=a["sealed"] or a["active_game"],
        proposition=a["proposition"],
        deadline_family=a["deadline_family"],
        event=a["event"],
        implies=tuple(a.get("implies", ())),
    )


def face(row, atoms):
    from app.utils.exceptional_discover_cards import compile_playable_card_draft

    a, b = (atoms[k] for k in row["members"])
    if (
        a["event"] == b["event"]
        or not competitive({"p_market": a["price"]}, {"p_market": b["price"]})
        or not all(
            isinstance(m[field], str) and m[field].strip()
            for m in (a, b)
            for field in (
                "label",
                "proposition",
                "deadline_family",
                "event",
                "domain",
                "predicate",
            )
        )
        or not all(m["eligible"] is True for m in (a, b))
        or row["verified"] is not True
    ):
        raise ValueError("ineligible pair")
    draft = compile_playable_card_draft(
        {
            "draft_id": "preview",
            "prompt_text": "Which is more likely?",
            "category": row["category"],
            "options": [
                {"label": m["label"], "probability": m["price"]} for m in (a, b)
            ],
        }
    )
    card = draft["card"]
    if (
        [x["label"] for x in card["preview_rows"]] != [a["label"], b["label"]]
        or any(x["percent"] is not None for x in card["preview_rows"])
        or len({x["label"].casefold() for x in card["preview_rows"]}) != 2
    ):
        raise ValueError("invalid blind face")
    return card


def _allocate(rows, panels=PANELS):
    import scipy

    history = defaultdict(set)
    for line in rows["offers"].values():
        history[line["version"]].update(line["stories"])
    if not VERSIONS <= history.keys():
        raise ValueError("missing offer history")
    atoms = rows["market_atoms"]
    pop = population(
        (_market(a) for a in atoms.values()),
        offers=history,
        membership=[(r["story"], []) for r in rows["story_membership"].values()],
    )
    plan = allocator.Plan(
        0, panels * UNION, 0, 0, {str(i): UNION for i in range(panels)}
    )
    cards = []
    for k, r in rows["forecasts"].items():
        if (
            type(r["panel"]) is not int
            or r["panel"] not in range(panels)
            or r["verified"] is not True
        ):
            raise ValueError("unreviewed panel")
        if panels == 7:
            # Screen before optimization. A calibration candidate must not
            # displace a competitive pair, even in an undrawn common slot.
            left, right = r["members"]
            if not competitive_trial_pair(
                r.get("bridge_family"), atoms[left]["price"], atoms[right]["price"]
            ):
                continue
        cards.append(
            allocator.Card(k, "pair", tuple(r["members"]), str(r["panel"]), r["weight"])
        )
    pools, quotas, groups = allocator._prepare(pop, cards, plan)
    # Request the sparse path explicitly. Never guess which solver was used.
    slate = allocator._large(
        {c.key: c for c in pools["pair"]}, quotas, groups, plan.caps, set(), 2_000_000
    )
    if slate is None:
        raise ValueError("no exact ILP certificate")
    return {
        "path": "scipy.optimize.milp",
        "version": scipy.__version__,
        "plan": asdict(plan),
        **asdict(slate),
    }


def _stratum(r):
    tags = (r.get("topic"), r.get("bridge_family"))
    if any(not isinstance(t, str) or not t.strip() for t in tags):
        raise ValueError("missing frozen stratum")
    return (
        r["control"],
        r["max_e1"] < 0.5 if not r["control"] else None,
        *(" ".join(t.casefold().split()) for t in tags),
    )


def _match(pool, d, metadata):
    buckets = defaultdict(lambda: ([], []))
    for i, sign in enumerate(d):
        if sign:
            buckets[_stratum(metadata[pool[i].key])][int(sign > 0)].append(i)
    pairs = []
    for a, b in buckets.values():
        if len(a) != len(b):
            raise ValueError("unbalanced topic or bridge stratum")
        pairs.extend((u, v, 2) for u, v in zip(sorted(a), sorted(b), strict=True))
    return pairs


def _panels(selected, panels=PANELS):
    comparison = []
    chances = []
    matches = []
    delta = []
    for panel in range(panels):
        pool = [
            power.Forecast(
                r["key"], r["max_e1"], r["residual"], r["control"], r["chance"]
            )
            for r in selected
            if r["panel"] == panel
        ]
        if len(pool) != UNION or any(r.chance is None for r in pool):
            raise ValueError("incomplete alternative")
        d, pairs = power.contrasts(pool, "great20")
        if panels == 7:
            pairs = _match(pool, d, {r["key"]: r for r in selected})
        if (
            Counter(d) != {-1: 5, 1: 5, 0: 15}
            or len(pairs) != 5
            or any(w != 2 for _, _, w in pairs)
        ):
            raise ValueError("need five matched changes per panel")
        alt = power._alternative(pool, d, "great20")
        if alt is None or abs(power.expected(d, alt, "great20") - 2) > 1e-8:
            raise ValueError("alternative below target")
        comparison.append(
            {
                "changes": [(pool[i].key, pool[j].key) for i, j, _ in pairs],
                "shared": [r.key for r, v in zip(pool, d, strict=True) if v == 0],
            }
        )
        matches.extend((i + len(delta), j + len(delta), w) for i, j, w in pairs)
        delta.extend(d)
        chances.extend(alt)
    joint = power._exact(matches, chances, 0.05, 12000, delta)
    if joint is None or not 0.80 <= joint <= 1 + 1e-12:
        raise ValueError("insufficient exact joint power")
    return comparison, joint


_COMMON = {k: tuple(itertools.combinations(range(15), k)) for k in (2, 3)}


def _seven_sample(panels, rng):
    # P(common) = (2 + 6*3)/(7*15). The small panel is randomized first.
    # Conditional HT uses 15/n after observing this allocation.
    short = rng.randrange(7)
    chosen = []
    for i, cell in enumerate(panels):
        n = 2 if i == short else 3
        ids = rng.choice(_COMMON[n])
        cell["draw"] = tuple(cell["shared"][j] for j in ids)
        cell["conditional_probability"] = [2, 15] if n == 2 else [1, 5]
        cell["conditional_weight"] = [15, 2] if n == 2 else [5, 1]
        chosen.extend(cell["draw"])
        for pair in cell["changes"]:
            chosen.extend(pair)
    rng.shuffle(chosen)
    return {
        "panel_tickets": 7,
        "two": len(_COMMON[2]),
        "three": len(_COMMON[3]),
    }, chosen


def _sample(panels, rng):
    if len(panels) == 7:
        return _seven_sample(panels, rng)
    # Same complete ticket table indexed against each panel's sorted common
    # list. Independent uniform draws without replacement within each panel.
    tickets = [(ids, 1) for ids in itertools.combinations(range(15), 5)]
    chosen = []
    for cell in panels:
        design = allocator.Design(
            tuple(
                (allocator.Slate(0, tuple(cell["shared"][i] for i in ids)), w)
                for ids, w in tickets
            )
        )
        draw = design.draw(rng)
        cell["draw"] = draw.keys
        chosen.extend(draw.keys)
        for pair in cell["changes"]:
            chosen.extend(pair)
    rng.shuffle(chosen)
    return tickets, chosen


def _design(selected, expected, seed, size):
    """Derive the entire draw in compiler order, including matching and weights."""
    panels, joint = _panels(selected, size)
    tickets, chosen = _sample(panels, random.Random(seed))
    mapping = {sha256_json([expected, seed, k])[:24]: k for k in chosen}
    if len(set(chosen)) != 90 or len(chosen) != 90 or len(mapping) != 90:
        raise ValueError("incomplete draw")
    return {
        "endpoint": "mean_delta_great20",
        "alpha": 0.05,
        "alternative_per_panel": 2,
        "changed_probability": [1, 1],
        "common_probability": [1, 3] if size == 6 else [4, 21],
        "panels": panels,
        "tickets": tickets,
        "mapping": mapping,
        "power": joint,
    }


def verify_seven_draw(blind, manifest):
    """Replay the frozen comparison before handoff, without running the solver.

    Independent pins and clearance are still required. Replay detects inconsistent
    exports even if the outer digest was computed after an assignment changed.
    """
    seed = manifest["seed"]
    expected = integrity._digest(manifest["input_sha256"])
    records = integrity._rows(manifest["forecast"], "key")
    commitment = sha256_json([seed, manifest["stamp"], 7])
    if (
        type(seed) is not int
        or len(records) != 7 * UNION
        or sha256_json(records) != manifest["audit"]["forecast_sha256"]
        or len({integrity._digest(r["audience"]) for r in records.values()}) != 1
        or any(
            type(r["panel"]) is not int or r["draw_commitment"] != commitment
            for r in records.values()
        )
    ):
        raise ValueError("inconsistent forecast evidence")
    design = _design(list(records.values()), expected, seed, 7)
    # JSON round trips convert tuples to lists and may sort object keys.
    # The list of blind cards, unlike the serialized mapping, is ordered.
    if sha256_json({k: manifest[k] for k in design}) != sha256_json(design) or [
        x["draft_id"] for x in blind
    ] != list(design["mapping"]):
        raise ValueError("inconsistent seven-panel draw")


def compile_trial(data, expected, *, seed, stamp, panels=PANELS):
    """Freeze once before any offer. Persist the returned pin separately."""
    if integrity.commitment(data) != expected or type(seed) is not int:
        raise ValueError("unbound inputs")
    rows = integrity._canonical(data)
    if not rows["forecasts"] or any(
        r["draw_commitment"]
        != sha256_json([seed, stamp] if panels == 6 else [seed, stamp, 7])
        for r in rows["forecasts"].values()
    ):
        raise ValueError("draw must be preregistered")
    size = _size(panels)
    proof = _allocate(rows, size)
    selected = [rows["forecasts"][k] for k in sorted(proof["keys"])]
    if len({integrity._digest(r["audience"]) for r in selected}) != 1 or any(
        _utc(r["frozen"]) > _utc(stamp) or _utc(stamp) >= _utc(r["expires"])
        for r in selected
    ):
        raise ValueError("invalid audience or timing")
    support = {**data, "forecasts": selected}
    # Audit the entire union, including the shared cards omitted by the draw.
    audit = integrity.audit(support, integrity.commitment(support))
    cards = {r["key"]: face(r, rows["market_atoms"]) for r in selected}
    hashes = {k: sha256_json(v) for k, v in cards.items()}
    if len(set(hashes.values())) != len(cards) or any(
        r["display_hash"] != hashes[r["key"]] for r in selected
    ):
        raise ValueError("changed or repeated card")
    design = _design(selected, expected, seed, size)
    blind = [
        {"draft_id": token, "card": cards[k]} for token, k in design["mapping"].items()
    ]
    manifest = {
        "proof": proof,
        **design,
        "audit": audit,
        "forecast": selected,
        "input_sha256": expected,
        "seed": seed,
        "stamp": stamp,
        "certified": True,
        "blind_sha256": sha256_json(blind),
    }
    if size == 7:
        atoms = rows["market_atoms"]
        manifest["member_facts"] = {
            k: {"story": atoms[k]["story"], "probability": atoms[k]["price"]}
            for r in selected
            for k in r["members"]
        }
    return blind, manifest, sha256_json(manifest)


def _flip_p(margins):
    """Two-sided exact sign randomization of whole independent cluster margins."""
    dist = Counter({0: 1})
    for d in margins:
        if d:
            nxt = Counter()
            for v, n in dist.items():
                nxt[v - d] += n
                nxt[v + d] += n
            dist = nxt
    observed = abs(sum(margins))
    return sum(n for v, n in dist.items() if abs(v) >= observed) / sum(dist.values())


def cluster_diagnostic(panels, records, hits):
    """Flip clusters as a unit. Exact under independent sign symmetry by block.

    Different assumptions: panel-local stratum shocks, common shocks across
    panels, or panel-wide shocks across strata. Diagnostics, not extra chances
    to declare success. None is robust to every possible joint dependence.
    """
    local = Counter()
    repeated = Counter()
    whole = Counter()
    for i, cell in enumerate(panels):
        for a, b in cell["changes"]:
            tag = _stratum(records[a])
            if tag != _stratum(records[b]):
                raise ValueError("changed stratum")
            gap = int(b in hits) - int(a in hits)
            local[i, tag] += gap
            repeated[tag] += gap
            whole[i] += gap
    return {
        "panel_strata": len(local),
        "repeated_strata": len(repeated),
        "cluster_p": _flip_p(list(local.values())),
        "across_panel_cluster_p": _flip_p(list(repeated.values())),
        "whole_margin_p": _flip_p(list(whole.values())),
    }


def score(blind, manifest, pin, answers, *, first_saves):
    """One exact audience, complete first saves. No guessing unobserved labels.

    first_saves maps each draft to sha256_json([pin, answer]) independently
    recorded by the source at first save. Rehashing the latest export cannot
    establish this provenance.

    Every changed slot is observed. Each sampled common slot represents three
    by Horvitz-Thompson in six panels, or 7.5 and 5 conditionally in seven. The common term cancels exactly in the paired delta.
    """
    if sha256_json(manifest) != pin or sha256_json(blind) != manifest["blind_sha256"]:
        raise ValueError("changed trial")
    mapping = manifest["mapping"]
    records = {r["key"]: r for r in manifest["forecast"]}
    if not isinstance(first_saves, dict) or set(first_saves) != set(mapping):
        raise ValueError("incomplete first saves")
    labels = {}
    for answer in answers:
        if first_saves.get(answer["draft_id"]) != sha256_json([pin, answer]):
            raise ValueError("changed first saves")
        k = mapping[answer["draft_id"]]
        r = records[k]
        if (
            k in labels
            or answer["audience"] != r["audience"]
            or answer["display_hash"] != r["display_hash"]
            or not _utc(manifest["stamp"])
            < _utc(answer["offered"])
            <= _utc(answer["graded"])
            < _utc(r["expires"])
            or answer["grade"] not in ("great", "keep", "dull", "fix", "drop")
        ):
            raise ValueError("unverified answer")
        labels[k] = answer["grade"]
    if set(labels) != set(mapping.values()):
        raise ValueError("incomplete trial")
    hits = {k for k, g in labels.items() if g == "great"}
    cells = []
    wins = losses = 0
    totals = [Counter(), Counter()]
    size = _size(len(manifest["panels"]))
    for cell in manifest["panels"]:
        left, right = map(set, zip(*cell["changes"], strict=True))
        cells.append((right, left))
        for a, b in cell["changes"]:
            wins += b in hits and a not in hits
            losses += a in hits and b not in hits
        for arm, keys in enumerate((left, right)):
            totals[arm].update(labels[k] for k in keys)
            for k in cell["draw"]:
                totals[arm][labels[k]] += 3 if size == 6 else 15 / len(cell["draw"])
    n = wins + losses
    p = min(1, 2 * sum(math.comb(n, j) for j in range(min(wins, losses) + 1)) / 2**n)
    return {
        **(cluster_diagnostic(manifest["panels"], records, hits) if size == 7 else {}),
        "panels": len(cells),
        "discordant_swaps": n,
        "variable_panels": sum(
            bool(hits & (a | b)) and not (a | b) <= hits for a, b in cells
        ),
        "delta_great20": (wins - losses) / size,
        "matched_p": p,
        "slot_p": _stratified_discordance(cells, hits)["p_value_two_sided"],
        "ht_per20": [
            {g: t[g] / size for g in ("great", "keep", "dull")} for t in totals
        ],
    }


def daily_counts(candidates, *, days):
    """Only aggregates. Require an independent brief review and full window coverage."""
    from app.utils.graded_card import rendered_percent
    from app.utils.guess_daily_writer import (
        is_disallowed_daily_subject,
        suggest_daily_relational_versus_pairs,
    )

    days = tuple(days)
    screened = []
    for r in candidates:
        if (
            r.get("brief_clear") is not True
            or r.get("exposure_clear") is not True
            or r.get("active_game") is not False
            or not set(days) <= set(r["eligible_days"])
            or type(r["id"]) is not int
            or r["id"] <= 0
            or not r["q"].strip()
            or not r["label"].strip()
            or is_disallowed_daily_subject(r["q"], r["label"], category=r["cat"])
        ):
            continue
        pct = rendered_percent(r["price"])
        if pct is not None and 4 <= pct <= 96:
            screened.append(
                {
                    "id": r["id"],
                    "q": r["q"],
                    "t": r["t"],
                    "cat": r["cat"],
                    "o": [[r["label"], pct]],
                }
            )
    if len(set(days)) != 5 or len({r["id"] for r in screened}) != len(screened):
        raise ValueError("ambiguous window")
    pairs = suggest_daily_relational_versus_pairs(
        sorted(screened, key=lambda x: x["id"])
    )
    return {"days": 5, "eligible_markets": len(screened), "suggestions": len(pairs)}


def snapshot_pressure(archive):
    """Aggregate-only shadow packing on known links. Never certify an archive.

    Supply funnel, then a conditional ceiling on the retrieved predicate
    edges. No invented current eligibility, display content or forecasts.
    """
    from .multi_index_retrieval import Population, retrieve
    from .real_wave_adapter import members

    coverage = getattr(archive, "warehouse", {}).get(
        "comparison_history", {"complete": False}
    )
    known = {}
    counts = {}
    for wave in sorted(VERSIONS):
        records = (
            [c.entry for c in archive.cards if c.wave == wave]
            if wave != "w10"
            else archive.bank
        )
        ids = [k for e in records for k in members(e)]
        roots = archive.roots(ids)
        known[wave] = roots
        counts[wave] = {
            "cards": len(records),
            "positions": len(ids),
            "distinct_atoms": len(set(ids)),
            "snapshot_matches": len(set(ids) & archive.atoms.keys()),
            "roots": len(roots),
        }
    # Explicit adverse activity is a graph exclusion. A missing activity
    # column permits only a noncertifying pressure test.
    active = archive.roots(
        k
        for k, a in archive.atoms.items()
        if "active_game" in a and a["active_game"] is not False
    )
    excluded = archive.seen | archive.reserved | active
    if any(not r or not r <= archive.seen for r in known.values()):
        raise ValueError("missing exclusions")
    raw = archive.atoms
    stages = {"snapshot": len(raw)}
    rows = list(raw.values())
    for name, check in (
        (
            "binary_book",
            lambda a: (
                a["atom_kind"] == "binary_market"
                and a["book_valid"]
                and a["taste_valid"]
                and not a["event_linked"]
                and a.get("p_market") is not None
                and 0 <= a["p_market"] <= 1
            ),
        ),
        (
            "outside_known_exclusions",
            lambda a: archive.roots([a["atom_id"]]).isdisjoint(excluded),
        ),
        (
            "positive_volume_noncrypto",
            lambda a: (a.get("volume_24h") or 0) > 0 and not a["is_crypto"],
        ),
        (
            "framed",
            lambda a: (
                a.get("sem__predicate_family")
                and a.get("sem__macro_domain")
                and not a.get("sem__is_arbitrary_line")
            ),
        ),
        ("subject_available", lambda a: a.get("alias_subject_id")),
    ):
        rows = [a for a in rows if check(a)]
        stages[name] = len(rows)
        stages[name + "_groups"] = len(archive.roots(a["atom_id"] for a in rows))

    atoms = {
        a["atom_id"]: Market(
            a["atom_id"],
            a["story_cluster_id"],
            a["alias_subject_id"],
            a["sem__predicate_family"],
            a["sem__macro_domain"],
            a["p_market"],
            event=a["parent_group_id"],
            proposition=a["twin_equivalence_id"],
            deadline_family=a["entailment_group_id"],
        )
        for a in rows
    }
    population_map = {k: sha256_json(archive.groups.find(("atom", k))) for k in atoms}
    pop = Population(atoms, population_map, frozenset())
    graph = retrieve(pop, band=(0.0, 1.0))
    edges = [
        allocator.Card(str(i), "pair", pair, "pool", 1)
        for i, (pair, channels) in enumerate(graph.items())
        if "predicate" in channels and atoms[pair[0]].event != atoms[pair[1]].event
    ]
    pools, _, groups = allocator._prepare(pop, edges, allocator.Plan(0, 0, 0, 0, {}))
    usable = {c.key: c for c in pools["pair"]}
    lo = 0
    hi = min(175, len(usable), len(set(pop.group.values())) // 2)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        try:
            certificate = allocator._large(
                usable, {"pair": mid}, groups, {}, set(), 2_000_000
            )
        except allocator.Infeasible:
            hi = mid - 1
        else:
            if certificate is None:
                raise ValueError("unverified packing")
            lo = mid
    return {
        "comparison_history": coverage,
        "unseen_certified": False,
        "history": counts,
        "funnel": stages,
        "predicate_edges": len(usable),
        "disjoint_up_to_175": lo,
        "shortfall": 175 - lo,
        "certified": False,
        "active_game_fields": sum("active_game" in a for a in raw.values()),
        "active_game_excluded_groups": len(active),
        "verified_forecasts": 0,
        "offers_created": 0,
    }
