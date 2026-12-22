"""Offline changed-slot trial. Inputs and outputs belong outside git.

Supply a wave_integrity export with independently pinned pre-offer facts.
Each forecast carries panel, audience digest, frozen timestamp, approved copy,
utility weight, pair clearance and chance under a specified alternative.
Markets carry canonical predicate, event, proposition, deadline, price, domain
and reviewed option label. See the in-memory fixture for the interchange shape.

compile_trial returns blind cards and a separate private replay manifest.
Retain the original input and both pins independently. No delivery mechanism.
Power assumes independent outcomes and the stated alternative. The primary
endpoint is the mean difference in Great counts over six local lists of 20.
"""

import itertools
import math
import random
from collections import Counter, defaultdict
from dataclasses import asdict

from . import joint_slate_optimizer as allocator
from . import power_and_ipw as power
from . import wave_integrity as integrity
from .competitive import competitive
from .eval_harness import _stratified_discordance
from .grade_checks import _utc
from .multi_index_retrieval import Market, population
from .schema import sha256_json

VERSIONS = {*(f"w{i}" for i in range(1, 11)), "w7b"}
PANELS = 6
UNION = 25
SAMPLE = 15


def readiness(counts, versions):
    if len(counts) != PANELS or any(type(x) is not int or x < 0 for x in counts):
        raise ValueError("invalid supply")
    return {
        "certified": False,
        "missing_history": len(VERSIONS - set(versions)),
        "missing_union": sum(max(0, UNION - n) for n in counts),
        "missing_draw": sum(max(0, SAMPLE - n) for n in counts),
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


def _allocate(rows):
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
        0, PANELS * UNION, 0, 0, {str(i): UNION for i in range(PANELS)}
    )
    cards = []
    for k, r in rows["forecasts"].items():
        if (
            type(r["panel"]) is not int
            or r["panel"] not in range(PANELS)
            or r["verified"] is not True
        ):
            raise ValueError("unreviewed panel")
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


def _panels(selected):
    comparison = []
    chances = []
    matches = []
    delta = []
    for panel in range(PANELS):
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


def _sample(panels, rng):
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


def compile_trial(data, expected, *, seed, stamp):
    """Freeze once before any offer. Persist the returned pin separately."""
    if integrity.commitment(data) != expected or type(seed) is not int:
        raise ValueError("unbound inputs")
    rows = integrity._canonical(data)
    if not rows["forecasts"] or any(
        r["draw_commitment"] != sha256_json([seed, stamp])
        for r in rows["forecasts"].values()
    ):
        raise ValueError("draw must be preregistered")
    proof = _allocate(rows)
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
    panels, joint = _panels(selected)
    tickets, chosen = _sample(panels, random.Random(seed))
    if len(set(chosen)) != 90 or len(chosen) != 90:
        raise ValueError("incomplete draw")
    blind = []
    mapping = {}
    for k in chosen:
        token = sha256_json([expected, seed, k])[:24]
        mapping[token] = k
        blind.append({"draft_id": token, "card": cards[k]})
    manifest = {
        "proof": proof,
        "endpoint": "mean_delta_great20",
        "alpha": 0.05,
        "alternative_per_panel": 2,
        "changed_probability": [1, 1],
        "common_probability": [1, 3],
        "audit": audit,
        "panels": panels,
        "tickets": tickets,
        "mapping": mapping,
        "forecast": selected,
        "input_sha256": expected,
        "seed": seed,
        "stamp": stamp,
        "power": joint,
        "certified": True,
        "blind_sha256": sha256_json(blind),
    }
    return blind, manifest, sha256_json(manifest)


def score(blind, manifest, pin, answers, *, first_saves):
    """One exact audience, complete first saves. No guessing unobserved labels.

    first_saves maps each draft to sha256_json([pin, answer]) independently
    recorded by the source at first save. Rehashing the latest export cannot
    establish this provenance.

    Every changed slot is observed. Each sampled common slot represents three
    by Horvitz-Thompson. The common term cancels exactly in the paired delta.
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
    for cell in manifest["panels"]:
        left, right = map(set, zip(*cell["changes"], strict=True))
        cells.append((right, left))
        for a, b in cell["changes"]:
            wins += b in hits and a not in hits
            losses += a in hits and b not in hits
        for arm, keys in enumerate((left, right)):
            totals[arm].update(labels[k] for k in keys)
            for k in cell["draw"]:
                totals[arm][labels[k]] += 3
    n = wins + losses
    p = min(1, 2 * sum(math.comb(n, j) for j in range(min(wins, losses) + 1)) / 2**n)
    return {
        "panels": len(cells),
        "discordant_swaps": n,
        "variable_panels": sum(
            bool(hits & (a | b)) and not (a | b) <= hits for a, b in cells
        ),
        "delta_great20": (wins - losses) / PANELS,
        "matched_p": p,
        "slot_p": _stratified_discordance(cells, hits)["p_value_two_sided"],
        "ht_per20": [
            {g: t[g] / PANELS for g in ("great", "keep", "dull")} for t in totals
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
