"""Offline pre-offer assignment lock and post-grade reconciliation, one study per DB.

The E/Checker JSON plan has batch, assignment_id, snapshot_id, grader_id,
is_founder (boolean), and proposal_sha256 for batches 1 and 2 (from the
generated private key). Each receipt has reviewer, plan_sha256 and one true
boolean for each of CHECKS. Batches 3–5
instead supply cards in the shape built by record_proposal, plus the design
fields checked below. Both independent receipts in receipts.{E,Checker} bind
the SHA-256 of the plan without receipts. The private handoff must authenticate
their provenance. A digest alone cannot authenticate who did the checking.

E returns assignment_id, snapshot_id, grader_id, manifest_sha256, and grades.
Each grade repeats the exact card_id, position, surface, display, atom_ids and
right_atom_ids, plus offered_at, graded_at (ISO timestamps with UTC offsets)
and raw_grade. No partial exports or unbound rows enter the learning set.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, datetime
from itertools import combinations, product
from pathlib import Path

from .combo_engine import subject_tokens
from .eval_harness import (
    _roc_auc,
    exact_discordant_permutation_test,
    hajek_ipw_estimate,
    judged_prefixes,
    paired_yield,
)
from .fresh_trial import fresh_components, is_control, validate as validate_trial
from .reconcile import _ordinal_flags, decode_grade
from .schema import sha256_json
from .split_guard import excluded_stories
from .stage_batches import BATCH_1_ID, BATCH_2_ID, _ensure_outside_git_repo, _write_once

GRADES = ("great", "keep", "dull", "fix", "drop")
CHOICES = ("left", "right", "both", "neither")
CHECKS = (
    "identity",
    "wording",
    "eligibility",
    "visibility",
    "retirement",
    "active_game_exclusion",
    "prior_offers",
    "blind",
    "pre_offer",
)
BIND = ("card_id", "position", "surface", "display", "atom_ids", "right_atom_ids")
IDENTITY = ("assignment_id", "snapshot_id", "grader_id")
FORECAST = (
    "rank_in_universe",
    "utility_score",
    "predicted_grade",
    "p_playable",
    "p_great",
    "w1_score",
    "w1_vector_json",
)


def _require(valid, reason="invalid or incomplete assignment"):
    if not valid:
        raise ValueError(reason)


def _unique(pairs):
    obj = dict(pairs)
    _require(len(pairs) == len(obj), "ambiguous JSON keys")
    return obj


def _read(path):
    _ensure_outside_git_repo(path)
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    json.dumps(data, allow_nan=False)
    _require(isinstance(data, dict))
    return data


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _time(value):
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError("invalid time") from None
    _require(parsed.tzinfo is not None, "timezone required")
    return parsed


def _connect(path, batch):
    _require(type(batch) is int and 1 <= batch <= 5)
    _ensure_outside_git_repo(path)
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN IMMEDIATE")
    return conn


def _get(conn, key):
    row = conn.execute(
        "SELECT value_json FROM run_metadata WHERE key=?", (key,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def _put(conn, key, value, stamp):
    original = _get(conn, key)
    if original is not None:
        _require(
            sha256_json(original) == sha256_json(value), "immutable checkpoint mismatch"
        )
        return
    conn.execute(
        "INSERT INTO run_metadata VALUES(?,?,?)",
        (key, json.dumps(value, allow_nan=False), stamp),
    )


def _forecasts(conn, proposal):
    forecasts = defaultdict(dict)
    for row in conn.execute(
        "SELECT * FROM prospective_predictions WHERE batch_id=?", (proposal,)
    ):
        members = forecasts[row["target_key"]]
        _require(row["model_id"] not in members, "duplicate forecast")
        members[row["model_id"]] = {k: row[k] for k in FORECAST}
    return dict(forecasts)


def record_proposal(conn, proposal, entries, blind, stamp):
    """Preserve the exact ordered display and model outputs as one proposal."""
    forecasts = _forecasts(conn, proposal)
    cards = []
    for entry, show in zip(entries, blind, strict=True):
        key = entry.get("atom_id") or entry["combo_id"]
        cards.append(
            {
                "target_key": key,
                "card_id": show["card_id"],
                "position": show["position"],
                "atom_ids": entry.get("atom_ids", [key]),
                "right_atom_ids": [],
                "display": {
                    k: show[k]
                    for k in ("prompt", "member_titles", "context_line", "face")
                    if k in show
                },
                "surface": "label_private_draft",
                "generator": entry.get("generator"),
                **({"match": entry["match"]} if entry.get("match") else {}),
                **(
                    {"member_test_v1": entry["member_test_v1"]}
                    if "member_test_v1" in entry
                    else {}
                ),
                "acquisition_arm": entry["acquisition_arm"],
                "sampling_propensity": entry["sampling_propensity"],
                **({"fresh_v1": entry["fresh_v1"]} if "fresh_v1" in entry else {}),
                **({"b1_input_v1": entry["b1_input_v1"]} if "b1_input_v1" in entry else {}),
                "predictions": forecasts[key],
            }
        )
    if proposal == BATCH_2_ID:
        validate_trial(cards, 2)
    elif proposal == BATCH_1_ID:
        validate_trial(cards, 1)
    if any("b1_input_v1" in c for c in cards):
        _discover_inputs(cards)
    _put(conn, "proposal:" + proposal, cards, stamp)
    return sha256_json(cards)


def _check_model_ranks(cards, batch):
    """Ranks are fixed by scores and stable identities before display shuffle."""
    models = set(cards[0]["predictions"])
    if batch == 2 and len(cards) == 50:
        _require(models == {"M_combo_prior_v1"}, "missing original whole forecast")
    _require(
        all(set(c["predictions"]) == models for c in cards),
        "incomplete original model coverage",
    )
    for name in models:
        ordered = sorted(
            cards,
            key=lambda c: (-c["predictions"][name]["utility_score"], c["target_key"]),
        )
        ranks = [c["predictions"][name]["rank_in_universe"] for c in ordered]
        _require(
            len(set(ranks)) == len(cards) and ranks == sorted(ranks),
            "rank inconsistent with original score order",
        )


def _cards(conn, plan, batch, size):
    for k in IDENTITY:
        _require(_text(plan.get(k)))
    _require(
        not plan["assignment_id"]
        .casefold()
        .replace("_", "-")
        .startswith("label-claim"),
        "claim exclusion",
    )
    _require(plan["grader_id"].strip().casefold() not in ("unknown", "grader:unknown"))
    _require(plan.get("batch") == batch and type(size) is int and size > 0)
    _require(type(plan.get("is_founder")) is bool, "missing grader role")
    _require(
        set(plan)
        == {
            *IDENTITY,
            "batch",
            "is_founder",
            "receipts",
            "proposal_sha256" if batch <= 2 else "cards",
            *({"observation_sha256"} if batch == 5 else set()),
        }
    )
    digest = sha256_json({k: v for k, v in plan.items() if k != "receipts"})
    reviewers = set()
    for role in ("E", "Checker"):
        receipt = plan["receipts"].get(role, {})
        _require(
            _text(receipt.get("reviewer"))
            and receipt.get("plan_sha256") == digest
            and all(receipt.get(k) is True for k in CHECKS),
            "missing independent pre-offer receipt",
        )
        reviewers.add(receipt["reviewer"].strip().casefold())
    _require(len(reviewers) == 2, "independent checker required")
    if batch <= 2:
        proposal = BATCH_1_ID if batch == 1 else BATCH_2_ID
        cards = _get(conn, "proposal:" + proposal)
        _require(
            cards and plan["proposal_sha256"] == sha256_json(cards),
            "missing or mismatched proposal",
        )
        _require(
            _forecasts(conn, proposal)
            == {c["target_key"]: c["predictions"] for c in cards},
            "proposal forecasts changed",
        )
    else:
        cards = plan["cards"]
    _require(isinstance(cards, list) and len(cards) == size, "incomplete deck")
    for field in ("card_id", "target_key"):
        _require(
            all(_text(c.get(field)) for c in cards)
            and len({c[field] for c in cards}) == size,
            "duplicate item",
        )
    for i, c in enumerate(cards, 1):
        _require(c.get("position") == i and type(c["position"]) is int)
        _require(_text(c.get("acquisition_arm")) and c.get("predictions"))
        prop = c.get("sampling_propensity")
        _require(
            type(prop) in (int, float) and 1e-12 <= prop <= 1,
            "invalid selection probability",
        )
        duel = c.get("surface") == "label_fun_choice"
        _require(
            c.get("surface")
            in ("label_triage", "label_private_draft", "label_fun_choice")
        )
        _require(
            duel == bool(c.get("right_atom_ids")) and (not duel or batch in (3, 5))
        )
        _require(isinstance(c.get("right_atom_ids"), list))
        display = c["display"]
        if duel:
            _require(set(display) == {"left", "right"})
        for side, ids in (
            (display["left"] if duel else display, c["atom_ids"]),
            (display["right"], c["right_atom_ids"]) if duel else (None, []),
        ):
            if side is None:
                _require(not duel and ids == [])
                continue
            _require(
                isinstance(ids, list)
                and ids
                and all(map(_text, ids))
                and len(set(ids)) == len(ids)
            )
            _require(
                set(side) <= {"prompt", "member_titles", "context_line", "face"}
                and _text(side.get("prompt"))
            )
            if len(ids) > 1:
                titles = side.get("member_titles")
                _require(
                    isinstance(titles, list)
                    and len(titles) == len(ids)
                    and all(map(_text, titles))
                )
                _require(len({t.strip().casefold() for t in titles}) == len(titles))
        _require(c["atom_ids"])
        for pred in c["predictions"].values():
            _require(pred.get("predicted_grade") in (CHOICES if duel else GRADES))
            _require(
                type(pred.get("rank_in_universe")) is int
                and pred["rank_in_universe"] >= 1
            )
            _require(
                type(pred.get("utility_score")) in (float, int)
                and math.isfinite(pred["utility_score"])
            )
            for name in ("p_great", "p_playable"):
                p = pred.get(name)
                _require(p is None or type(p) in (int, float) and 0 <= p <= 1)
    if batch == 1 and size == 50:
        from .stage_batches import FIXED_MODELS

        expected = {*FIXED_MODELS, "B2_FunRank_Hashed", "E1_SingleStack"}
        _require(
            all(set(c["predictions"]) == expected for c in cards),
            "incomplete original model coverage",
        )
    if batch in (1, 2):
        _check_model_ranks(cards, batch)
    return cards


def _marks(conn, snapshot, ids, excluded, *, at=None):
    marks = set()
    for aid in ids:
        atom = conn.execute(
            """SELECT m.atom_id,m.twin_equivalence_id,m.entailment_group_id,m.story_cluster_id,
            m.alias_subject_id,m.resolution_date,s.primary_entity FROM market_atoms m
            LEFT JOIN atom_semantics s ON s.atom_id=m.atom_id WHERE m.atom_id=? AND m.snapshot_id=?
            AND book_valid=1 AND taste_valid=1 AND event_linked=0 AND is_sealed_eval=0 AND cv_fold BETWEEN 0 AND 4""",
            (aid, snapshot),
        ).fetchone()
        _require(
            atom is not None and atom["story_cluster_id"] not in excluded,
            "ineligible, held out or missing atom",
        )
        marks.update(("subject", s) for s in subject_tokens(dict(atom)))
        if at and atom["resolution_date"]:
            _require(at < _time(atom["resolution_date"]), "market already resolved")
        for k in (
            "atom_id",
            "twin_equivalence_id",
            "entailment_group_id",
            "story_cluster_id",
            "alias_subject_id",
        ):
            if atom[k]:
                marks.add((k, atom[k]))
    return marks


def _study(batch):
    return f"prospective_v1_{batch}"


def _sequence(conn, plan):
    """A second real offer must be reviewed against a completed first study."""
    if plan["batch"] != 2:
        return
    prior = _get(conn, _study(1))
    result = _get(conn, _study(1) + ":result")
    _require(
        prior
        and result
        and prior["grader_id"] == plan["grader_id"]
        and len(prior["cards"]) == 50
        and len(_check_result(conn, prior)) == 50,
        "complete and evaluate the singles first",
    )
    # Both pre-offer checks have to bind the *returned* first study.
    _require(
        all(
            plan["receipts"][r].get("prior_result_sha256") == sha256_json(result)
            for r in ("E", "Checker")
        ),
        "fresh review after singles required",
    )


def component_sample(cards, budget=50):
    """Commit complete blocks before the first whole can be judged.

    One slot per component plus one duel. Solve for the largest achievable
    fill, with a stable identity-based order independent of votes or scores.
    """
    blocks = [tuple(c["atom_ids"]) for c in cards]
    _require(all(2 <= len(b) <= 5 for b in blocks), "invalid whole")
    _require(
        len(set(a for b in blocks for a in b)) == sum(map(len, blocks)),
        "repeated ingredient in study",
    )
    choices = {0: ()}
    for block in sorted(
        blocks, key=lambda b: sha256_json(["components-v1", sorted(b)])
    ):
        for n, selected in sorted(choices.items(), reverse=True):
            cost = n + len(block) + 1
            if cost <= budget:
                choices.setdefault(cost, selected + (block,))
    size = max(choices)
    return {
        "slots": size,
        "unfilled": budget - size,
        "blocks": [list(x) for x in choices[size]],
    }


def _check_challenger_combos(path, cards):
    """A challenger whole needs its own verified wording and ordered options."""
    from .combo_engine import _FRAME_CLAIMS
    from .combo_verification import verified_bindings, verified_display_sha

    required = set()
    for card in cards:
        left = card["discover_side"] == "right"
        members = card["atom_ids" if left else "right_atom_ids"]
        arm = card["acquisition_arm"]
        generator = card.get("generator")
        _require(not card.get("match"), "control is not a challenger")
        if len(members) == 1:
            _require(
                arm == "exploit_e1" and generator in (None, "E1_SingleStack"),
                "invalid standalone challenger arm",
            )
        else:
            _require(
                generator in _FRAME_CLAIMS
                and generator != "matched_random_control"
                and arm
                == ("G5" if generator.startswith("G5") else generator.split("_")[0]),
                "invalid combination challenger arm",
            )
            shown = card["display"]["left" if left else "right"]
            digest = sha256_json({k: v for k, v in shown.items() if k != "face"})
            required.add((generator, tuple(members), digest))
    if required:
        statuses = verified_bindings(path)
        approved = {
            (key[0].partition(":")[0], key[1], digest)
            for key, digest in verified_display_sha(path).items()
            if statuses.get(key) in {"verified", "coincidence"}
        }
        _require(required <= approved, "unverified challenger combination")


def _position_balance(cards, batch):
    """Check frozen order, without assuming a balanced order proves randomization."""
    ordered = sorted(cards, key=lambda c: c["position"])
    if batch == 5:
        # Equal overall totals cannot identify a side effect correlated with time.
        return all(
            a["discover_side"] != b["discover_side"]
            for a, b in zip(ordered[::2], ordered[1::2], strict=False)
        )
    blocks = defaultdict(list)
    parity = defaultdict(list)
    for index, c in enumerate(ordered):
        if c.get("block_id"):
            if (
                blocks[c["block_id"]]
                and ordered[index - 1].get("block_id") != c["block_id"]
            ):
                return False  # Complementary chunks can confound style with order.
            blocks[c["block_id"]].append(
                (c["shown_wording_style"], c["difficulty"], len(c["atom_ids"]) == 2)
            )
            parity[c["position"] % 2].append(blocks[c["block_id"]][-1])
    if len(blocks) < 2:
        return False
    # Interleaving complementary blocks can put one style in every odd
    # position despite perfect balance within blocks. Check global parity.
    for rows in parity.values():
        for levels in zip(*rows, strict=True):
            if 2 * max(Counter(levels).values()) > len(levels) + 1:
                return False
    for position in zip(*blocks.values(), strict=True):
        for levels in zip(*position, strict=True):
            if 2 * max(Counter(levels).values()) > len(blocks) + 1:
                return False
    return True


def _design(conn, path, plan, cards, batch, *, as_of=None):
    snapshot = plan["snapshot_id"]
    now = as_of or datetime.now(UTC)
    provenance = conn.execute(
        "SELECT exported_at FROM catalog_snapshots WHERE snapshot_id=?", (snapshot,)
    ).fetchone()
    _require(provenance and _time(provenance[0]) <= now, "unknown or future snapshot")
    from .exposure import offer_components

    distinct = batch in (1, 2, 5)
    parent = None
    if batch == 3:
        parent = _get(conn, _study(2))
        _require(
            parent and _get(conn, _study(2) + ":result"),
            "prior batch must be evaluated first",
        )
        _check_result(conn, parent)
    excluded, components = offer_components(
        conn, plan["grader_id"], current_batch=batch, component_parent=parent
    )

    # Earlier comparisons can arrive after selection. Reapply the fresh
    # inventory's wording links to newly known exclusions at every check,
    # including the component study of a fresh pair deck.
    origin = parent["cards"] if parent else cards
    if batch in (1, 2, 3) and any("fresh_v1" in c for c in origin):
        frozen = None
        selection = [c.get("fresh_v1", {}).get("selection") for c in origin]
        if any(s is not None for s in selection):
            digest = (selection[0] or {}).get("partition_sha256")
            _require(
                _text(digest)
                and all(s and s.get("partition_sha256") == digest for s in selection),
                "mixed exposure partitions",
            )
            frozen = _get(conn, "exposure_partition:" + digest)
            _require(
                isinstance(frozen, dict) and sha256_json(frozen) == digest,
                "missing or changed exposure partition",
            )
        excluded, components, _ = fresh_components(
            conn, components, excluded, frozen=frozen
        )

    def groups(members):
        marks = _marks(conn, snapshot, members, excluded, at=now)
        return {components[k] for f, k in marks if f == "story_cluster_id"}

    used = set()
    block_by_group = {}
    for c in cards:
        left, right = groups(c["atom_ids"]), groups(c["right_atom_ids"])
        if batch == 4:
            # Repeated measures are intentional *within* an experimental
            # block only. Each reference is its own independent unit.
            unit = (
                ("reference", c["card_id"])
                if c["acquisition_arm"] == "reference"
                else ("factorial", c.get("block_id"))
            )
            for group in left | right:
                _require(
                    block_by_group.setdefault(group, unit) == unit,
                    "related factorial blocks",
                )
        if batch == 5:
            _require(left.isdisjoint(right), "overlapping duel")
        if distinct:
            current = left | right
            _require(not used.intersection(current), "repeated story or ingredient")
            used.update(current)
    from .card_faces import check_frozen_faces, visible_key

    check_frozen_faces(conn, cards, excluded, batch)
    for c in cards:
        if c["right_atom_ids"]:
            _require(
                visible_key(c["display"]["left"]) != visible_key(c["display"]["right"]),
                "identical visible choices",
            )
    if batch in (1, 2):
        _check_model_ranks(cards, batch)
        from .fresh_trial import PAIR_QUOTAS

        fresh = validate_trial(cards, batch)
        if fresh:
            record = cards[0]["fresh_v1"]
            if "selection" in record:
                from .competitive import recheck_inventory

                recheck_inventory(conn, cards)
            _require(
                record["grader_sha256"] == sha256_json(plan["grader_id"])
                and record["snapshot_id"] == plan["snapshot_id"],
                "different trial population",
            )
            if batch == 2:
                first = _get(conn, "proposal:" + BATCH_1_ID) or []
                if "selection" in record:
                    from .competitive import check_slate

                    check_slate(cards, batch, first)
                _require(
                    first
                    and validate_trial(first, 1)
                    and first[0]["fresh_v1"]["input_sha256"] == record["input_sha256"]
                    and sum(c["fresh_v1"]["exception"] for c in first + cards) <= 2,
                    "different inventory or exception budget",
                )
    if batch == 1:
        for c in cards:
            atom = conn.execute(
                "SELECT atom_kind,raw_title FROM market_atoms WHERE atom_id=?",
                (c["target_key"],),
            ).fetchone()
            _require(
                atom
                and atom["atom_kind"] in ("binary_market", "field_market")
                and atom["raw_title"] == c["display"]["prompt"]
            )
        _require(
            all(
                len(c["atom_ids"]) == 1 and c["atom_ids"][0] == c["target_key"]
                for c in cards
            )
        )
        if len(cards) == 50:
            _require(
                Counter(c["acquisition_arm"] for c in cards)
                == {
                    "exploit_e1": 14,
                    "blind_spot_sleeper": 10,
                    "discover_incumbent": 10,
                    "disagreement_uncertainty": 10,
                    "random_control": 6,
                },
                "missing singles arm",
            )
        return
    if batch == 2:
        from .combo_verification import verified_bindings, verified_display_sha

        matched = set()
        anchors = {
            c["target_key"]
            for c in cards
            if len(c["atom_ids"]) == 2 and c["generator"] != "matched_random_control"
        }
        verified = verified_bindings(path)
        displays = verified_display_sha(path)
        for c in cards:
            key = (c["target_key"], tuple(c["atom_ids"]))
            generator = c["generator"]
            verdict = (
                "control"
                if generator == "matched_random_control"
                else ("coincidence" if generator.startswith("G5") else "verified")
            )
            if verdict == "control":
                link = c.get("match")
                _require(
                    link
                    and link["method"] in ("fam", "prob")
                    and link["anchor"] in anchors - matched
                    and len(c["atom_ids"]) == 2,
                    "unmatched control",
                )
                matched.add(link["anchor"])
            else:
                _require(not c.get("match"))
            for forecast in c["predictions"].values():
                vector = json.loads(forecast.get("w1_vector_json") or "{}")
                _require(
                    set(vector) == set("abcde")
                    and all(type(v) is int and v in (0, 1) for v in vector.values())
                    and sum(vector.values()) == forecast.get("w1_score"),
                    "invalid W1 forecast",
                )
                _require(
                    forecast["predicted_grade"]
                    == {5: "great", 4: "keep", 3: "dull"}.get(
                        sum(vector.values()), "drop"
                    ),
                    "W1 disagreement",
                )
            _require(
                len(c["atom_ids"]) > 1
                and verified.get(key) == verdict
                and displays.get(key)
                == sha256_json({k: v for k, v in c["display"].items() if k != "face"}),
                "missing matching Tier-2 result",
            )
        if len(cards) == 50 and fresh and "selection" in record:
            _require(
                sum(is_control(c) for c in cards) == 10,
                "missing competitive controls",
            )
        elif len(cards) == 50:
            _require(
                Counter(c["acquisition_arm"] for c in cards)
                == (
                    PAIR_QUOTAS
                    if fresh
                    else {
                        "G1": 6,
                        "G1b": 4,
                        "G2": 8,
                        "G3": 6,
                        "G4": 6,
                        "G5": 8,
                        "G6": 6,
                        "matched_random_control": 6,
                    }
                ),
                "missing combination arm",
            )
        return
    prior = _get(conn, _study(batch - 1))
    _require(
        prior
        and prior["grader_id"] == plan["grader_id"]
        and _get(conn, _study(batch - 1) + ":result"),
        "prior batch must be evaluated first",
    )
    _check_result(conn, prior)
    if batch == 3:
        _require(snapshot == prior["snapshot_id"])
        cohort = prior.get("component_sample")
        _require(
            cohort == component_sample(prior["cards"]),
            "missing original component sample",
        )
        _require(len(cards) == cohort["slots"], "incomplete component sample")
        previous = {tuple(c["atom_ids"]): c["display"] for c in prior["cards"]}
        planned = {tuple(block) for block in cohort["blocks"]}
        parts = [tuple(c["atom_ids"]) for c in cards if not c["right_atom_ids"]]
        components = {c["atom_ids"][0]: c for c in cards if not c["right_atom_ids"]}
        _require(all(k == c["target_key"] for k, c in components.items()))
        _require(
            all(c["right_atom_ids"] for c in cards[len(parts) :]),
            "judge components before duels",
        )
        for block in planned:
            for key, text in zip(block, previous[block]["member_titles"], strict=True):
                _require(
                    key in components and components[key]["display"]["prompt"] == text,
                    "missing or altered component",
                )
        duels = [c for c in cards if c["right_atom_ids"]]
        _require(
            components and len({c["strongest_model"] for c in duels}) == 1,
            "one strongest-part model required",
        )
        _check_model_ranks(list(components.values()), 3)
        sides = Counter()
        groups = set()
        for c in duels:
            whole, part = tuple(c["atom_ids"]), tuple(c["right_atom_ids"])
            side = "left"
            if len(whole) == 1:
                whole, part, side = part, whole, "right"
            _require(
                whole in previous
                and c["display"][side] == previous[whole]
                and whole not in groups
            )
            _require(
                len(part) == 1
                and part[0] in whole
                and part[0] == c["strongest_atom_id"]
            )
            model = c["strongest_model"]
            _require(
                all(
                    a in components and model in components[a]["predictions"]
                    for a in whole
                )
            )
            best = min(
                whole,
                key=lambda a: (
                    -components[a]["predictions"][model]["utility_score"],
                    a,
                ),
            )
            _require(
                best == part[0]
                and components[best]["display"]
                == c["display"]["right" if side == "left" else "left"],
                "duel lacks the strongest frozen component",
            )
            groups.add(whole)
            sides[side] += 1
        _require(
            duels
            and groups == planned
            and abs(sides["left"] - sides["right"]) <= 1
            and Counter(parts) == Counter((a,) for group in groups for a in group),
            "unbalanced or incomplete synergy block",
        )
    elif batch == 4:
        # Pairs are a fixed subset of a compact set. Within either cardinality
        # all four wording × difficulty cells must use identical ordered atoms.
        blocks = defaultdict(dict)
        displays = set()
        # Six eight-cell blocks plus two independent reference cards at n=50.
        anchors = [c for c in cards if c["acquisition_arm"] == "reference"]
        _require(len(anchors) == len(cards) % 8 and len(cards) >= 8)
        from .combo_engine import _display_title

        for c in cards:
            shown = c["display"]
            signature = visible_key(shown)
            _require(signature not in displays, "identical factorial conditions")
            displays.add(signature)
            expected = [
                _display_title(
                    dict(
                        conn.execute(
                            "SELECT raw_title,canonical_proposition,atom_kind FROM market_atoms WHERE atom_id=?",
                            (aid,),
                        ).fetchone()
                    )
                )
                for aid in c["atom_ids"]
            ]
            _require(
                shown.get("member_titles") == expected, "unordered factorial labels"
            )
            if c["acquisition_arm"] == "reference":
                _require(not c.get("block_id") and len(c["atom_ids"]) >= 2)
                continue
            _require(
                _text(c.get("block_id"))
                and _text(c.get("shown_wording_style"))
                and _text(c.get("difficulty"))
            )
            atom_ids = tuple(c["atom_ids"])
            _require(len(atom_ids) >= 2)
            cells = blocks[c["block_id"]]
            cell = (c["shown_wording_style"], c["difficulty"], len(atom_ids) == 2)
            _require(cell not in cells)
            cells[cell] = atom_ids
        common = set(next(iter(blocks.values())))
        for cells in blocks.values():
            _require(set(cells) == common, "factor levels differ between blocks")
            styles, levels = [{key[i] for key in cells} for i in (0, 1)]
            _require(
                len(styles) == len(levels) == 2
                and set(cells) == set(product(styles, levels, [True, False]))
            )
            subsets = [
                {v for k, v in cells.items() if k[2] == pair} for pair in (True, False)
            ]
            _require(
                all(len(s) == 1 for s in subsets)
                and set(next(iter(subsets[0]))) < set(next(iter(subsets[1])))
            )
        if len(blocks) > 1:
            _require(_position_balance(cards, 4), "unbalanced factorial positions")
    else:
        from .discover_observation import verify

        verify(conn, plan, cards, now)
        _check_challenger_combos(path, cards)
        for c in cards:
            ids = c["atom_ids" if c["discover_side"] == "right" else "right_atom_ids"]
            model = "E1_SingleStack" if len(ids) == 1 else "M_combo_prior_v1"
            _require(model in c["predictions"], "missing challenger forecast")
        _require(_position_balance(cards, 5), "unbalanced duel positions")
        sides = Counter(c["discover_side"] for c in cards)
        _require(
            set(sides) <= {"left", "right"} and abs(sides["left"] - sides["right"]) <= 1
        )
        for c in cards:
            _require(
                c["right_atom_ids"]
                and not set(c["atom_ids"]) & set(c["right_atom_ids"])
                and c["display"]["left"] != c["display"]["right"]
                and c["discover_snapshot_id"] == snapshot
                and c["discover_display_sha256"]
                == sha256_json(c["display"][c["discover_side"]])
            )


def _kind(c):
    return (
        "single_atom"
        if len(c["atom_ids"]) == 1 and not c["right_atom_ids"]
        else "combination"
    )


def _lock_rows(conn, study, *, create=False):
    if study["batch"] == 2:
        validate_trial(study["cards"], 2)
    key = _study(study["batch"])
    digest = sha256_json(study)
    rows = []
    for c in study["cards"]:
        for model, p in c["predictions"].items():
            rows.append(
                (
                    sha256_json([key, model, c["card_id"]]),
                    key,
                    model,
                    study["frozen_at"],
                    digest,
                    _kind(c),
                    c["target_key"],
                    p.get("p_playable"),
                    p.get("p_great"),
                    float(p["utility_score"]),
                    p["predicted_grade"],
                    p.get("w1_score"),
                    p.get("w1_vector_json"),
                    p["rank_in_universe"],
                    c["acquisition_arm"],
                    float(c["sampling_propensity"]),
                    c.get("generator"),
                )
            )
    if create:
        conn.executemany(
            "INSERT INTO prospective_predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
    current = conn.execute(
        "SELECT * FROM prospective_predictions WHERE batch_id=? ORDER BY prediction_id",
        (key,),
    )
    _require(
        [tuple(row) for row in current] == sorted(rows), "frozen predictions changed"
    )
    return {
        "batch": study["batch"],
        "count": len(study["cards"]),
        "predictions_logged": len(rows),
        "manifest_sha256": digest,
        "frozen_at": study["frozen_at"],
    }


def freeze_batch(
    warehouse_db_path: Path,
    out_dir: Path,
    *,
    batch: int,
    size: int = 50,
    plan_path: Path | None = None,
) -> dict:
    """Lock one checked plan. A retry can only reproduce the identical blind deck."""
    _ensure_outside_git_repo(out_dir)
    _require(plan_path is not None, "a checked assignment plan is required")
    plan = _read(plan_path)
    with closing(_connect(warehouse_db_path, batch)) as conn, conn:
        existing = _get(conn, _study(batch))
        if batch == 3:
            prior = _get(conn, _study(2))
            _require(
                prior and prior.get("component_sample"), "missing prior batch sample"
            )
            size = prior["component_sample"]["slots"]
        if batch == 5:
            from .discover_observation import OBSERVATION, counts

            evidence = _get(conn, OBSERVATION)
            _require(evidence, "need observed Discover first page")
            size = counts(evidence)["eligible"]
        cards = _cards(conn, plan, batch, size)
        if batch <= 2 and size == 50:
            from .push_to_grade import _project

            _sequence(conn, plan)
            # Validate reader limits before creating any immutable forecast.
            _project(cards, plan["assignment_id"], combo=batch == 2, frozen=True)
        _require(not _get(conn, _study(batch) + ":result"), "study already graded")
        if not existing:
            for previous in range(1, 6):
                saved = _get(conn, _study(previous))
                _require(
                    not saved or saved["assignment_id"] != plan["assignment_id"],
                    "assignment reused",
                )
            _require(
                not conn.execute(
                    "SELECT 1 FROM unified_judgments WHERE slate_id=?",
                    (plan["assignment_id"],),
                ).fetchone(),
                "previously judged assignment",
            )
        _design(conn, warehouse_db_path, plan, cards, batch)
        frozen_at = existing["frozen_at"] if existing else datetime.now(UTC).isoformat()
        study = {**plan, "cards": cards, "frozen_at": frozen_at}
        if batch == 2:
            study["component_sample"] = component_sample(cards)
        _put(conn, _study(batch), study, frozen_at)
        summary = _lock_rows(conn, study, create=not existing)
    # A failure after COMMIT can only leave a private lock without a display.
    # It can be retried safely. Never publish the assignment before committing.
    out_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    blind = {
        "manifest_sha256": summary["manifest_sha256"],
        "cards": [
            {k: c[k] for k in ("position", "card_id", "surface", "display")}
            for c in cards
        ],
    }
    _write_once(
        out_dir / f"study_{batch}_blind.json",
        json.dumps(blind, ensure_ascii=False, sort_keys=True),
    )
    return summary


def _hajek(pairs):
    outcomes, propensities = zip(*pairs, strict=True)
    return hajek_ipw_estimate(
        outcomes, propensities, clip_max=max(1 / p for p in propensities)
    )


def _forecast_errors(labels, calls):
    """All five constant calls are descriptive checks on this exact pool."""
    _require(labels.keys() == calls.keys(), "incomplete forecast comparison")
    matrix = {g: dict.fromkeys(GRADES, 0) for g in GRADES}
    for key, actual in labels.items():
        _require(actual in GRADES and calls[key] in GRADES, "expected ordinal grades")
        matrix[actual][calls[key]] += 1
    correct = sum(matrix[g][g] for g in GRADES)
    comparisons = {}
    for g, row in matrix.items():
        shared = row[g]
        support = sum(row.values())
        comparisons[g] = {
            "constant_correct": support,
            "both_correct": shared,
            "model_only_correct": correct - shared,
            "constant_only_correct": support - shared,
            "net_correct": correct - support,
        }
    return {
        "n": len(labels),
        "correct": correct,
        "actual_by_predicted": matrix,
        "vs_constant_grade": comparisons,
    }


def _discover_inputs(cards):
    """Count input status separately from the scored numeric baseline."""
    states = ("missing", "zero", "negative", "positive")
    known = [c["b1_input_v1"] for c in cards if "b1_input_v1" in c]
    for state in known:
        _require(
            type(state) is dict
            and set(state) == {"input", "suppressed"}
            and state["input"] in states
            and type(state["suppressed"]) is bool,
            "invalid Discover source state",
        )
    return {
        "known": len(known),
        "unknown": len(cards) - len(known),
        "inputs": (
            {key: sum(s["input"] == key for s in known) for key in states}
            if known
            else None
        ),
        "suppressed": sum(s["suppressed"] for s in known) if known else None,
        "suppressed_positive": (
            sum(s["suppressed"] and s["input"] == "positive" for s in known)
            if known
            else None
        ),
    }


def _probability_coverage(rows, models):
    """Audit saved probabilities separately from grade calls and ranking utility."""

    def summarize(group, model):
        # None means absent. A literal 0 is a valid, scored forecast.
        scored = [(y, ps[model]) for y, ps, _ in group if ps[model] is not None]
        n = len(scored)
        positives = sum(y for y, _, _ in group)
        hits = sum(y for y, _ in scored)
        error = math.fsum((p - y) ** 2 for y, p in scored)
        return {
            "n": len(group),
            "positives": positives,
            "predicted": n,
            "missing": len(group) - n,
            "missing_positives": positives - hits,
            "scored_only": {
                "n": n,
                "positives": hits,
                "comparisons": hits * (n - hits),
                "auc": _roc_auc([y for y, _ in scored], [p for _, p in scored]),
                "squared_error_sum": error if n else None,
                "brier": error / n if n else None,
            },
        }

    result = {}
    for field, positives, eligible in (
        ("p_great", ("great",), GRADES),
        ("p_playable", ("great", "keep"), ("great", "keep", "dull")),
    ):
        # Earlier B2 rows copied the Great score into both other fields.
        # Preserve those records without crediting an unsupported target.
        origins = {
            "B0_Random": "random_baseline",
            "B1_Discover_Incumbent": "normalized_discover_proxy",
            "B2_FunRank_Hashed": (
                "great_head" if field == "p_great" else "unsupported_great_only"
            ),
            "E1_SingleStack": (
                "playable_times_conditional_great"
                if field == "p_great"
                else "playable_head"
            ),
        }
        origins = {m: origins.get(m, "unspecified") for m in models}
        supported = [m for m in models if origins[m] != "unsupported_great_only"]
        observations = [
            (
                int(grade in positives),
                {m: card["predictions"].get(m, {}).get(field) for m in models},
                card.get("acquisition_arm") == "random_control" or is_control(card),
            )
            for card, grade in rows
            if grade in eligible
        ]
        ignored = {}
        for model in models:
            if model not in supported:
                ignored[model] = sum(ps[model] is not None for _, ps, _ in observations)
                for _, ps, _ in observations:
                    ps[model] = None
        # Include missing whole model records in the denominator. Never
        # silently change the sampled pool to obtain a complete comparison.
        pools = {
            "all": observations,
            "controls": [obs for obs in observations if obs[2]],
            "non_controls": [obs for obs in observations if not obs[2]],
            "common_scored": [
                obs
                for obs in observations
                if supported and all(obs[1][m] is not None for m in supported)
            ],
        }
        result[field] = {
            "positive_grades": list(positives),
            "eligible_grades": list(eligible),
            "excluded": len(rows) - len(observations),
            "fill_rule": "none",
            "origins": origins,
            "common_models": supported,
            "ignored_stored_values": ignored,
            "by_model": {
                m: {name: summarize(group, m) for name, group in pools.items()}
                for m in models
            },
        }
    return result


def _measure(rows):
    """rows contains only ordinal grades, one judge, one card shape."""
    labels = {c["card_id"]: g for c, g in rows}
    counts = Counter(labels.values())
    result = {
        "n": len(rows),
        "counts": dict(counts),
        "hajek": {
            k: _hajek([(int(g == k), c["sampling_propensity"]) for c, g in rows])
            for k in GRADES
        },
    }
    all_models = sorted(set.union(*(set(c["predictions"]) for c, g in rows)))
    missing = {
        name: sum(name not in c["predictions"] for c, _ in rows) for name in all_models
    }
    result["coverage"] = {
        "common_scored": sum(
            all(m in c["predictions"] for m in all_models) for c, _ in rows
        ),
        "missing_by_model": missing,
        "probabilities": _probability_coverage(rows, all_models),
        "great": counts["great"],
        "plain_keep": counts["keep"],
        "great_keep_supported": bool(counts["great"] and counts["keep"]),
        "great_keep_comparisons": counts["great"] * counts["keep"],
        "great_rest_comparisons": counts["great"] * (len(rows) - counts["great"]),
    }
    if "B1_Discover_Incumbent" in all_models:
        result["coverage"]["discover_inputs"] = _discover_inputs([c for c, _ in rows])
    models = [name for name in all_models if not missing[name]]
    great = {k for k, g in labels.items() if g == "great"}
    scores = {}
    picks = {}
    rankings = {}
    for model in models:
        ordered = sorted(
            rows,
            key=lambda x: (
                x[0]["predictions"][model]["rank_in_universe"],
                x[0]["card_id"],
            ),
        )
        rankings[model] = [
            (c["card_id"], c["predictions"][model]["utility_score"]) for c, _ in ordered
        ]
        calls = {
            c["card_id"]: c["predictions"][model]["predicted_grade"] for c, g in ordered
        }
        predicted = {k for k, g in calls.items() if g == "great"}
        gk = [
            (c["predictions"][model]["utility_score"], g == "great")
            for c, g in ordered
            if g in ("great", "keep")
        ]
        errors = _forecast_errors(labels, calls)
        score = {
            "accuracy": errors["correct"] / errors["n"],
            "exact_grade": errors,
            "great_call_precision": (
                len(predicted & great) / len(predicted) if predicted else None
            ),
            "great_call_recall": len(predicted & great) / len(great) if great else None,
            "great_keep_auc": _roc_auc([int(y) for _, y in gk], [s for s, _ in gk]),
            "great_rest_utility_auc": _roc_auc(
                [int(g == "great") for _, g in ordered],
                [c["predictions"][model]["utility_score"] for c, _ in ordered],
            ),
        }
        # Scored subsets are diagnostic only. The full-pool metrics remain
        # unavailable even if only a single control lacks a probability.
        coverage = result["coverage"]["probabilities"]["p_great"]["by_model"][model][
            "all"
        ]
        complete = coverage["scored_only"] if not coverage["missing"] else {}
        score["great_rest_probability_auc"] = complete.get("auc")
        score["great_brier"] = complete.get("brier")
        if len(rows) >= 20:
            top = {c["card_id"] for c, g in ordered[:20]}
            picks[model] = top
            score.update(
                top20=dict(Counter(labels[k] for k in top)),
                precision_at_20=len(top & great) / 20,
                recall_at_20=len(top & great) / len(great) if great else None,
            )
        score["judged_order"] = judged_prefixes(
            [(g, c["predictions"][model]["utility_score"]) for c, g in ordered]
        )
        scores[model] = score
    result["models"] = scores
    result["paired_yield"] = paired_yield(labels, rankings)
    # The credited lists above are restricted to the judged pool. Separately
    # compare complete ORIGINAL prefixes, where a duplicate credits both lists.
    # Membership in an acquisition arm is never a substitute for original rank.
    result["judged_pool_only"] = True
    result["original_prefixes"] = []
    if all(len(c["atom_ids"]) == 1 for c, _ in rows):
        for cutoff in (10, 20):
            prefixes = {}
            positions = {}
            for name in all_models:
                members = [
                    (c["card_id"], c["predictions"][name]["rank_in_universe"])
                    for c, _ in rows
                    if name in c["predictions"]
                    and c["predictions"][name]["rank_in_universe"] <= cutoff
                ]
                positions[name] = len({rank for _, rank in members})
                if not missing[name] and positions[name] == len(members) == cutoff:
                    prefixes[name] = {k for k, _ in members}
            for a, b in combinations(all_models, 2):
                entry = {
                    "cutoff": cutoff,
                    "model": b,
                    "baseline": a,
                    "model_ranks_graded": positions[b],
                    "baseline_ranks_graded": positions[a],
                    "status": "incomplete_prefix",
                }
                if a in prefixes and b in prefixes:
                    entry.update(
                        status="complete",
                        **exact_discordant_permutation_test(
                            prefixes[b], prefixes[a], great
                        ),
                    )
                result["original_prefixes"].append(entry)
    result["discordant"] = [
        {
            "model": b,
            "baseline": a,
            **exact_discordant_permutation_test(picks[b], picks[a], great),
        }
        for a, b in combinations(picks, 2)
    ]
    return result


def _grade_cells(counts):
    """Only emit observed cells. A missing control is not a zero success rate."""
    return {
        size: {
            arm: {"n": sum(hist.values()), "counts": {g: hist[g] for g in GRADES}}
            for arm, hist in groups.items()
        }
        for size, groups in counts.items()
    }


def _generator_yield(answers):
    """Separate selected yield from the paired comparison within size and family."""
    # Use the frozen anchor, never the shuffled question's own generator,
    # display position or predicted grade. Do not publish arbitrary source keys.
    families = {"G1", "G1b", "G2", "G3", "G4", "G5", "G5a", "G5b", "G6"}
    controls = {c["match"]["anchor"]: g for c, g in answers if c.get("match")}
    counts = defaultdict(lambda: defaultdict(lambda: defaultdict(Counter)))
    for c, grade in answers:
        if is_control(c):
            continue
        family = (c.get("generator") or "").partition("_")[0]
        size = str(len(c["atom_ids"]))
        group = counts[size][family if family in families else "other"]
        group["model"][grade] += 1
        if c["target_key"] in controls:
            group["matched_anchors"][grade] += 1
            group["controls"][controls[c["target_key"]]] += 1
    return {size: _grade_cells(by_family) for size, by_family in counts.items()}


def _component_yield(complete, no_great, ordinary):
    """Keep the full denominator even if every group has a Great part."""
    report = _grade_cells(complete)
    for size, groups in report.items():
        for arm, cell in groups.items():
            subset = no_great.get(size, {}).get(arm, Counter())
            narrow = ordinary.get(size, {}).get(arm, Counter())
            n_ordinary = sum(narrow.values())
            cell.update(
                no_great_part={
                    "n": sum(subset.values()),
                    "counts": {g: subset[g] for g in GRADES},
                },
                great_without_great_part_per_100_fully_judged=(
                    100 * subset["great"] / cell["n"]
                ),
                great_per_100_ordinary_opportunities=(
                    100 * narrow["great"] / n_ordinary if n_ordinary else None
                ),
            )
    return report


def _report(conn, batch, answers):
    result = {"status": "evaluated", "batch": batch, "count": len(answers)}
    shapes = defaultdict(list)
    arms = defaultdict(Counter)
    votes = Counter()
    decisive = []
    controls = set()
    control_votes = Counter()
    if batch == 3:
        parent = _get(conn, _study(2))
        controls = {
            tuple(c["atom_ids"])
            for c in parent["cards"]
            if is_control(c)
        }
    for c, g in answers:
        if c["right_atom_ids"]:
            favored = "left" if len(c["atom_ids"]) > 1 else "right"
            if batch == 5:
                favored = "left" if c["discover_side"] == "right" else "right"
            if (
                batch == 3
                and tuple(c["atom_ids"] if favored == "left" else c["right_atom_ids"])
                in controls
            ):
                control_votes[
                    g
                    if g in ("both", "neither")
                    else ("whole" if g == favored else "part")
                ] += 1
                continue
            if g in ("both", "neither"):
                votes[g] += 1
            else:
                votes["challenger" if g == favored else "baseline"] += 1
                decisive.append((int(g == favored), c["sampling_propensity"]))
            continue
        shape = {1: "single", 2: "pair"}.get(len(c["atom_ids"]), "set")
        shapes[shape].append((c, g))
        arms[(shape, c["acquisition_arm"])][g] += 1
    result["by_shape"] = {
        shape: _measure(rows) for shape, rows in shapes.items() if batch != 4
    }
    if batch in (1, 2) and any("fresh_v1" in c for c, g in answers):
        if batch == 2:
            from .fresh_trial import report

            result["fresh_trial"] = report(answers)
        else:
            result["structured_by_shape"] = {
                shape: _measure(
                    [
                        (c, g)
                        for c, g in group
                        if c["acquisition_arm"] != "random_control"
                    ]
                )
                for shape, group in shapes.items()
            }
            result["by_shape_includes_controls"] = True
    result["arm_counts_descriptive_only"] = True
    result["arms"] = [
        {"shape": shape, "arm": arm, "counts": dict(hist)}
        for (shape, arm), hist in arms.items()
    ]
    if batch in (4, 5):
        result["assignment_design"] = {
            "position_balance": _position_balance([c for c, g in answers], batch),
            "randomization": "requires_independent_verification",
            "interpretation": "descriptive_only",
        }
    if votes:
        result["sign_test_weighting"] = "unweighted_decisive_votes"
        n = votes["challenger"] + votes["baseline"]
        p = sum(math.comb(n, i) for i in range(votes["challenger"], n + 1)) / 2**n
        result["whole_vs_part" if batch == 3 else "model_vs_discover"] = {
            "votes": dict(votes),
            "decisive_n": n,
            "hajek_decisive_win_rate": _hajek(decisive) if n else None,
            "exact_p_greater": p if n else None,
        }
    if batch == 2:
        # Study 2 has passed the disjoint-identity and complete export checks.
        # Keep controls for their separate matched test only.
        from .combo_audit import leave_pair_out, member_test_report

        # Preserve the complete draw for auditing. Adding easy controls can
        # raise its AUC with no change at all in the order of model picks.
        # Filter before computing denominators, ranks and forecast coverage.
        result["by_shape_includes_controls"] = True
        structured = {
            shape: [(c, g) for c, g in group if not is_control(c)]
            for shape, group in shapes.items()
        }
        result["structured_by_shape"] = {
            shape: _measure(group) for shape, group in structured.items() if group
        }
        result["member_test_v1"] = {
            shape: member_test_report(group) for shape, group in structured.items() if group
        }
        result["retrospective_combo_ranking"] = {
            shape: leave_pair_out(group) for shape, group in structured.items() if group
        }
        # Keep the full ranked population distinct from the matched subset.
        # An absent control group has no rate, even when all direct grades exist.
        anchors = {c["match"]["anchor"] for c, _ in answers if c.get("match")}
        direct_keys = {
            c["target_key"] for group in structured.values() for c, _ in group
        }
        counts = defaultdict(lambda: defaultdict(Counter))
        for c, g in answers:
            by_size = counts[str(len(c["atom_ids"]))]
            name = "model" if c["target_key"] in direct_keys else "controls"
            by_size[name][g] += 1
            if c["target_key"] in anchors:
                by_size["matched_anchors"][g] += 1
        result["whole_by_option_count"] = _grade_cells(counts)
        result["selected_by_size_and_generator"] = _generator_yield(answers)
        great = {c["target_key"]: int(g == "great") for c, g in answers}
        paired = [
            (great[c["match"]["anchor"]], great[c["target_key"]])
            for c, g in answers
            if c.get("match")
        ]
        if paired:
            wins = paired.count((1, 0))
            n = wins + paired.count((0, 1))
            result["matched_pairs"] = {
                "n": len(paired),
                "structured_great": sum(a for a, b in paired),
                "control_great": sum(b for a, b in paired),
                "discordant_n": n,
                "exact_p_greater": (
                    sum(math.comb(n, i) for i in range(wins, n + 1)) / 2**n
                    if n
                    else None
                ),
            }
    if batch == 3:
        grades = {}
        for c, g in answers:
            if c["right_atom_ids"]:
                continue
            (aid,) = c["atom_ids"]
            _require(aid not in grades, "duplicate part response")
            grades[aid] = g
        synergy = defaultdict(Counter)
        control_synergy = defaultdict(Counter)
        complete = defaultdict(lambda: defaultdict(Counter))
        no_great = defaultdict(lambda: defaultdict(Counter))
        ordinary = defaultdict(lambda: defaultdict(Counter))
        planned = parent["component_sample"]["blocks"]
        blocks = {tuple(b) for b in planned}
        _require(len(blocks) == len(planned), "duplicate planned whole")
        observed = set()
        covered = Counter()
        for row in _check_result(conn, parent):
            members = json.loads(row["atom_ids_json"])
            if tuple(members) not in blocks:
                continue
            _require(tuple(members) not in observed, "duplicate whole outcome")
            observed.add(tuple(members))
            _require(
                all(grades.get(k) in GRADES for k in members),
                "incomplete part responses",
            )
            whole = row["canonical_grade"]
            _require(whole in GRADES, "invalid whole grade")
            size = str(len(members))
            shape = "pair" if len(members) == 2 else "set"
            arm = "controls" if tuple(members) in controls else "model"
            covered[shape] += 1
            complete[size][arm][whole] += 1
            parts = {grades[k] for k in members}
            if "great" not in parts:
                no_great[size][arm][whole] += 1
            if parts <= {"keep", "dull"}:
                ordinary[size][arm][whole] += 1
                bucket = control_synergy if arm == "controls" else synergy
                bucket[shape][whole] += 1
        _require(observed == blocks, "missing whole outcomes")
        result["component_yield_by_option_count"] = _component_yield(
            complete, no_great, ordinary
        )
        result["component_coverage"] = {
            "parent_wholes": len(parent["cards"]),
            "planned": len(blocks),
            "not_sampled": len(parent["cards"]) - len(blocks),
            "complete": dict(covered),
            "missing": 0,
            "parts": len(grades),
            "order": "whole_then_parts_then_duel",
            "first_exposure": False,
        }
        result["ordinary_parts_by_option_count"] = _grade_cells(ordinary)
        result["whole_given_ordinary_parts"] = {k: dict(v) for k, v in synergy.items()}
        result["sampled_controls"] = {
            "n": len(controls & blocks),
            "votes": dict(control_votes),
            "whole_given_ordinary_parts": {
                k: dict(v) for k, v in control_synergy.items()
            },
        }
    if batch == 4:
        # Each complete block contributes a single contrast per factor.
        # Never treat the eight variants of the same atoms as independent.
        blocks = defaultdict(Counter)
        cells = defaultdict(list)
        for c, g in answers:
            if c.get("block_id"):
                levels = (
                    c["shown_wording_style"],
                    c["difficulty"],
                    len(c["atom_ids"]) == 2,
                )
                cells[levels].append((g, c["sampling_propensity"]))
                blocks[c["block_id"]][levels] = int(g == "great")
        result["factorial"] = [
            {
                "style": s,
                "difficulty": d,
                "pair": p,
                "counts": dict(Counter(g for g, _ in v)),
                "hajek_great": _hajek([(int(g == "great"), pi) for g, pi in v]),
            }
            for (s, d, p), v in cells.items()
        ]
        effects = {}
        for axis, name in enumerate(("style", "difficulty", "pair")):
            levels = sorted({cell[axis] for cell in cells})
            contrasts = [
                sum(
                    (1 if cell[axis] == levels[1] else -1) * count
                    for cell, count in block.items()
                )
                for block in blocks.values()
            ]
            n = sum(v != 0 for v in contrasts)
            smaller = min(sum(v < 0 for v in contrasts), sum(v > 0 for v in contrasts))
            effects[name] = {
                "levels": levels,
                "delta_great_rate": sum(contrasts) / (4 * len(blocks)),
                "discordant_blocks": n,
                "exact_p_two_sided": (
                    min(
                        1.0, 2 * sum(math.comb(n, i) for i in range(smaller + 1)) / 2**n
                    )
                    if n
                    else None
                ),
            }
        result["factor_effects"] = effects
    return result


def _insert(conn, study, c, row, g):
    duel = bool(c["right_atom_ids"])
    kind = (
        ("group_vs_single" if study["batch"] == 3 else "pairwise_pref")
        if duel
        else "ordinal_5"
    )
    ordinal, fix, drop = _ordinal_flags(g, kind)
    cluster, fold = conn.execute(
        "SELECT story_cluster_id,cv_fold FROM market_atoms WHERE atom_id=?",
        (c["atom_ids"][0],),
    ).fetchone()
    if _kind(c) == "combination":
        cluster = "group:" + sha256_json([c["atom_ids"], c["right_atom_ids"]])
        fold = None
    conn.execute(
        """INSERT INTO unified_judgments (
        judgment_uid,grader_id,is_founder,graded_at,as_of_snapshot_id,surface,slate_id,
        population_regime,judgment_type,target_kind,item_key,atom_ids_json,right_atom_ids_json,
        shown_text_json,shown_wording_style,raw_grade,canonical_grade,ordinal_target,
        playable_if_fixed,unsuitable,sampling_propensity,story_cluster_id,cv_fold,
        retrospective_cv_only,source_file)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sha256_json([study["assignment_id"], study["grader_id"], c["card_id"]]),
            study["grader_id"],
            int(study["is_founder"]),
            row["graded_at"],
            study["snapshot_id"],
            c["surface"],
            study["assignment_id"],
            _study(study["batch"]),
            kind,
            _kind(c),
            c["target_key"],
            json.dumps(c["atom_ids"]),
            json.dumps(c["right_atom_ids"]),
            json.dumps(c["display"]),
            c.get("shown_wording_style"),
            row["raw_grade"],
            g,
            ordinal,
            fix,
            drop,
            c["sampling_propensity"],
            cluster,
            fold,
            0,
            "prospective",
        ),
    )


def _bound_grades(conn, study):
    rows = conn.execute(
        "SELECT * FROM unified_judgments WHERE slate_id=? ORDER BY judgment_uid",
        (study["assignment_id"],),
    ).fetchall()
    expected = {
        sha256_json([study["assignment_id"], study["grader_id"], c["card_id"]])
        for c in study["cards"]
    }
    _require(
        expected == {r["judgment_uid"] for r in rows},
        "missing or substituted judgments",
    )
    return sha256_json([dict(r) for r in rows]), rows


def _handoff(conn, study, *, create=False):
    """An immutable first handoff is required before any display."""
    key = _study(study["batch"]) + ":handoff"
    original = _get(conn, key)
    if original is None and create:
        stamp = datetime.now(UTC).isoformat()
        original = {"manifest_sha256": sha256_json(study), "checked_at": stamp}
        _put(conn, key, original, stamp)
    _require(
        original
        and original["manifest_sha256"] == sha256_json(study)
        and _time(original["checked_at"]) >= _time(study["frozen_at"]),
        "missing or changed pre-offer handoff",
    )
    return original


def _chronology(study, rows, handoff):
    """Use actual first displays in frozen order, never answer/export order."""
    _require(set(rows) == {c["card_id"] for c in study["cards"]}, "missing display")
    start = _time(handoff["checked_at"])
    previous = None
    prior_offer = None
    explicit = ["first_display_at" in row for row in rows.values()]
    _require(all(explicit) or not any(explicit), "partial display receipts")
    last_part_grade = None
    displays = []
    for c in study["cards"]:
        row = rows[c["card_id"]]
        offered = _time(row["offered_at"])
        graded = _time(row["graded_at"])
        _require(offered > start, "first display must follow handoff")
        _require(prior_offer is None or prior_offer <= offered, "offer order changed")
        prior_offer = offered
        # Bulk availability can be simultaneous. In that case E must also
        # provide an original individual first-display receipt on every row.
        shown = _time(row.get("first_display_at", row["offered_at"]))
        _require(offered <= shown <= graded, "invalid first display time")
        _require(previous is None or previous < shown, "first displays out of order")
        if study["batch"] == 3:
            if c["right_atom_ids"]:
                _require(
                    last_part_grade and last_part_grade < shown,
                    "grade components before duels",
                )
            else:
                last_part_grade = max(graded, last_part_grade or graded)
        displays.append(shown)
        previous = shown
    return displays


def _check_result(conn, study):
    result = _get(conn, _study(study["batch"]) + ":result")
    _lock_rows(conn, study)
    digest, rows = _bound_grades(conn, study)
    _require(
        result
        and result.get("handoff_sha256") == sha256_json(_handoff(conn, study))
        and result["judgments_sha256"] == digest
        and result["manifest_sha256"] == sha256_json(study),
        "changed study",
    )
    return rows


def completed_for_refit(conn: sqlite3.Connection, grader_id: str) -> set[str]:
    """Release only completed founder singles for an explicit subsequent fit."""
    _require(_text(grader_id), "one exact grader is required")
    eligible = set()
    for batch in (1, 3):
        key = _study(batch)
        result = _get(conn, key + ":result")
        if not result:
            continue
        study = _get(conn, key)
        if study["grader_id"] != grader_id or not study["is_founder"]:
            continue
        rows = _check_result(conn, study)
        eligible.update(
            r["judgment_uid"]
            for r in rows
            if r["target_kind"] == "single_atom" and r["judgment_type"] == "ordinal_5"
        )
    return eligible


def evaluate_batch(warehouse_db_path: Path, *, batch: int, grades_path: Path) -> dict:
    """Reject missing, late-bound, duplicate, or mixed assignments atomically."""
    export = _read(grades_path)
    key = _study(batch)
    with closing(_connect(warehouse_db_path, batch)) as conn, conn:
        study = _get(conn, key)
        _require(study is not None, "missing pre-offer freeze")
        summary = _lock_rows(conn, study)
        _require(
            all(export.get(k) == study[k] for k in IDENTITY)
            and export.get("manifest_sha256") == summary["manifest_sha256"],
            "mismatched assignment",
        )
        rows = export.get("grades")
        _require(
            isinstance(rows, list) and len(rows) == len(study["cards"]),
            "complete export required",
        )
        by_id = {row["card_id"]: row for row in rows}
        _require(len(by_id) == len(rows), "duplicate grade")
        now = datetime.now(UTC)
        answers = []
        prior = _get(conn, key + ":result")
        if prior:
            _require(
                prior["export_sha256"] == sha256_json(export), "changed grade export"
            )
            _require(
                prior["judgments_sha256"] == _bound_grades(conn, study)[0],
                "judgments changed",
            )
            _check_result(conn, study)
            return prior["report"]
        _require(
            not conn.execute(
                "SELECT 1 FROM unified_judgments WHERE slate_id=?",
                (study["assignment_id"],),
            ).fetchone(),
            "assignment already graded elsewhere",
        )
        handoff = _handoff(conn, study)
        displays = _chronology(study, by_id, handoff)
        _design(
            conn,
            warehouse_db_path,
            study,
            study["cards"],
            batch,
            as_of=min(_time(row.get("offered_at")) for row in rows),
        )
        excluded = excluded_stories(conn)
        for c in study["cards"]:
            row = by_id.get(c["card_id"], {})
            _require(
                all(
                    k in row and sha256_json(row[k]) == sha256_json(c[k]) for k in BIND
                ),
                "identity or display mismatch",
            )
            _require(
                all(row.get(k, study[k]) == study[k] for k in IDENTITY),
                "mixed grader or assignment",
            )
            _require(
                _time(study["frozen_at"])
                < _time(row["offered_at"])
                <= _time(row["graded_at"])
                <= now,
                "invalid offer or grade timing",
            )
            _require(
                row.get("manifest_sha256", summary["manifest_sha256"])
                == summary["manifest_sha256"]
            )
            _require(_text(row.get("raw_grade")))
            try:
                g = decode_grade(c["surface"], row["raw_grade"])
            except ValueError:
                raise ValueError("invalid raw grade") from None
            _marks(
                conn,
                study["snapshot_id"],
                c["atom_ids"] + c["right_atom_ids"],
                excluded,
                at=_time(row["graded_at"]),
            )
            _insert(conn, study, c, row, g)
            answers.append((c, g))
        report = _report(conn, batch, answers)
        if batch == 5:
            from .discover_observation import verify

            report["discover_page"] = verify(conn, study, study["cards"], max(displays))
        _put(
            conn,
            key + ":result",
            {
                "report": report,
                "handoff_sha256": sha256_json(handoff),
                "first_displays": [t.isoformat() for t in displays],
                "export_sha256": sha256_json(export),
                "manifest_sha256": summary["manifest_sha256"],
                "judgments_sha256": _bound_grades(conn, study)[0],
            },
            now.isoformat(),
        )
        return report
