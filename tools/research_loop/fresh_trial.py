"""Same-inventory prospective trial. No network, guesses about freshness or retrospective scores."""

from __future__ import annotations

import math
from collections import Counter
from decimal import Decimal

from .contract_keys import contract_keys
from .eval_harness import (
    _roc_auc,
    judged_prefixes,
    exact_discordant_permutation_test,
    paired_yield,
)
from .schema import sha256_json
from .split_guard import subject_keys
from .topic_priors import features

# 40 two-way questions, ten matched shuffles. No change to the older study.
PAIR_QUOTAS = {
    "G1": 6,
    "G1b": 4,
    "G2": 7,
    "G3": 5,
    "G4": 6,
    "G5": 7,
    "G6": 5,
    "matched_random_control": 10,
}
RUBRIC = ("snap", "humor", "lift", "play")
METHODS = ("prior", "e2", "standalone_agnostic")


def tenths(values):
    """Four 0–4 slots, each measured to one decimal. Never invent a tie-break."""
    if not isinstance(values, dict) or values.keys() != set(RUBRIC):
        raise ValueError("incomplete whole-card rubric")
    score = 0
    for value in values.values():
        if type(value) not in (int, float) or not 0 <= value <= 4:
            raise ValueError("invalid whole-card rubric")
        x = Decimal(str(value)) * 10
        if x != int(x):
            raise ValueError("expected rubric in tenths")
        score += int(x)
    return score


def identities(row):
    """All subject spellings share a namespace. Keep unrelated ID types separate."""
    for field in ("alias_subject_id", "primary_entity", "secondary_entity", "subject"):
        for token in subject_keys(row.get(field)) - {"unknown"}:
            yield "subject", token
    for field in ("raw_title", "canonical_proposition", "title"):
        for token in subject_keys(row.get(field)):
            yield "wording", token
    for field in (
        "atom_id",
        "market_id",
        "parent_group_id",
        "twin_equivalence_id",
        "entailment_group_id",
        "story_cluster_id",
    ):
        if row.get(field) is not None and str(row[field]).strip():
            yield field, str(row[field])
    for key in contract_keys(row.get("source") or row.get("venue"), row.get("external_id")):
        yield "venue", key


def fresh_components(
    conn, components, excluded, historical=frozenset(), *, screen=None, frozen=None
):
    """Connect current stories through every identity, including ineligible bridges."""
    from .atomize import _UnionFind
    from .competitive import cluster_key

    names = list(dict.fromkeys(components.values()))
    index = {name: i for i, name in enumerate(names)}
    links = _UnionFind(len(names))
    seen = {}
    blocked = set(excluded)
    # Replay the original graph alongside newly arrived offers and aliases.
    # Never use a previous partition as a substitute for a fresh exposure check.
    if frozen is not None:
        if (frozen.keys() | (set(frozen.values()) - {None})) - components.keys():
            raise ValueError("missing story from frozen exposure partition")
        for story, root in frozen.items():
            if root is None:
                blocked.add(story)
            else:
                links.union(index[components[story]], index[components[root]])
    stories = {}
    rows = conn.execute(
        """SELECT m.atom_id,m.story_cluster_id,m.market_id,m.source,m.external_id,m.parent_group_id,
        m.twin_equivalence_id,m.entailment_group_id,m.alias_subject_id,m.raw_title,m.canonical_proposition,
        s.primary_entity,s.secondary_entity FROM market_atoms m LEFT JOIN atom_semantics s ON s.atom_id=m.atom_id"""
    )
    for row in rows:
        a = dict(row)
        story = stories[a["atom_id"]] = a["story_cluster_id"]
        group = index[components[story]]
        keys = list(identities(a))
        if screen and (cluster := cluster_key(screen.get(a["atom_id"]))):
            keys.append(("entity_cluster", cluster))
        for key in keys:
            if key in historical:
                blocked.add(story)
            links.union(group, seen.setdefault(key, group))

    # Resolve the roots only after all bridges are known. This same partition
    # also keeps two new offers from reusing an as yet ungraded proposition.
    groups = {
        story: names[links.find(index[name])] for story, name in components.items()
    }
    denied = {groups[story] for story in blocked}
    return {s for s, group in groups.items() if group in denied}, groups, stories


class FreshTrial:
    """Apply roster and exposure checks before selecting either deck."""

    def __init__(self, conn, evidence, components, excluded, grader, now):
        from .prospective import _time

        [(snapshot, stamp)] = conn.execute(
            "SELECT snapshot_id,exported_at FROM catalog_snapshots"
        ).fetchall()
        if (
            not grader
            or evidence["grader_id"] != grader
            or snapshot != evidence["snapshot_id"]
            or not _time("2026-12-20T00:00:00Z") <= _time(stamp) <= now
            or evidence["public_inventory"] is not True
            or evidence["complete_history"] is not True
        ):
            raise ValueError("missing fresh public inventory or prior-wave evidence")
        through = evidence["through_wave"]
        history = evidence["waves"]
        if (
            type(through) is not int
            or through < 7
            or set(history) != {str(i) for i in range(1, through + 1)}
        ):
            raise ValueError("missing earlier wave")
        from .competitive import cluster_key, selection_input

        self.screen = selection_input(evidence) if through >= 8 else None
        deny = set()
        # Include historical reserve members even when they disappeared
        # before the new inventory, using structural identities only.
        for wave in [evidence["reserved"], *history.values()]:
            if not wave or not isinstance(wave, list):
                raise ValueError("empty prior wave")
            for member in wave:
                keys = set(identities(member))
                if not keys or not any(
                    k in {"venue", "market_id", "atom_id"} for k, v in keys
                ):
                    raise ValueError("unresolved previous member")
                deny.update(keys)
                if self.screen:
                    for row in (member, self.screen.get(member.get("atom_id"))):
                        if cluster := cluster_key(row):
                            deny.add(("entity_cluster", cluster))
        self.excluded, self.components, stories = fresh_components(
            conn, components, excluded, deny, screen=self.screen
        )
        if self.screen:
            # Persist connectivity once in the private warehouse. No rubric,
            # answer, subject text or cluster name is needed for replay.
            # Union-find representatives depend on scan order. A stable
            # canonical member keeps retries byte-identical.
            anchors = {}
            self.partition = {}
            for story in sorted(self.components):
                if story in self.excluded:
                    self.partition[story] = None
                else:
                    anchor = anchors.setdefault(self.components[story], story)
                    if anchor != story:
                        self.partition[story] = anchor
            self.partition_sha256 = sha256_json(self.partition)
        self.allowed = {
            k
            for k, stamp0 in evidence["first_public_at"].items()
            if k in stories
            and stories[k] not in self.excluded
            and (not self.screen or cluster_key(self.screen.get(k)))
            and _time("2026-12-20T00:00:00Z") <= _time(stamp0) <= _time(stamp)
        }
        self.pair_features = evidence.get("pair_features")
        self.scores = evidence["scores"]
        self.digest = sha256_json(evidence)
        self.grader = grader
        self.snapshot = snapshot
        self.exceptions = set()
        self.extra = {}

    def prepare(self, rows, *, combo):
        mainstream, challengers = [], []
        for key, members in rows:
            if not all(a["atom_id"] in self.allowed for a in members):
                continue
            if combo and len(members) != 2:
                continue
            selection = {}
            if self.screen:
                from .competitive import check_features, competitive, screen_member

                clusters = [screen_member(m, self.screen) for m in members]
                if not all(clusters) or (combo and not competitive(*members)):
                    continue
                for m, cluster in zip(members, clusters, strict=True):
                    m["_screen_cluster"] = cluster
                selection = {
                    "partition_sha256": self.partition_sha256,
                    "clusters": clusters,
                    "screen": [self.screen[m["atom_id"]] for m in members],
                }
                if combo:
                    check_features(self.pair_features)
                    selection.update(
                        legs=[{"p_market": m["p_market"]} for m in members],
                        features=self.pair_features,
                        p_great=self.scores.get(key, {}).get("p_great"),
                    )
            soft = features(members)
            rare = any(soft.values())
            score = self.scores.get(key)
            if score is None:
                if combo or rare:
                    continue
                total = None
            else:
                if score["members"] != [m["atom_id"] for m in members]:
                    raise ValueError("wrong member order in rubric")
                total = tenths(score["rubric"])
                if combo and (
                    type(score["e2"]) not in (float, int) or not 0 <= score["e2"] <= 1
                ):
                    raise ValueError("invalid E2 score")
            if rare:
                if total < 135:
                    continue
                challengers.append((-total, key))
            else:
                mainstream.append(key)
            self.extra[key] = {
                "input_sha256": self.digest,
                **({"selection": selection} if selection else {}),
                "features": {
                    **soft,
                    **(
                        {"tier2_" + k: v for k, v in score["rubric"].items()}
                        if score
                        else {}
                    ),
                },
                "exception": rare,
                "tenths": total,
            }
        # Bound the exception pool before sampling. The budget is shared by
        # both decks. No requirement to use a slot or backfill below the bar.
        for _, key in sorted(challengers)[: max(0, 2 - len(self.exceptions))]:
            self.exceptions.add(key)
            mainstream.append(key)
        return set(mainstream)

    def interleave(self, pool, offset):
        """Pool nominations in turn within an operator, before display shuffle."""
        orders = []
        for method in METHODS:

            def order(c, name=method):
                key = c.combo_id
                value = {
                    "prior": c.score,
                    "e2": self.scores[key]["e2"],
                    "standalone_agnostic": self.extra[key]["tenths"],
                }[name]
                return -value, key

            orders.append(iter(sorted(pool, key=order)))
        seen = set()
        result = []
        while len(seen) < len(pool):
            source = orders[(offset + len(seen)) % len(orders)]
            c = next((c for c in source if c.combo_id not in seen), None)
            if c is None:
                raise ValueError("duplicate trial candidate")
            seen.add(c.combo_id)
            result.append(c)
        return result

    def bind(self, entries, combo):
        for entry in entries:
            key = entry["combo_id" if combo else "atom_id"]
            record = dict(
                self.extra[key],
                grader_sha256=sha256_json(self.grader),
                snapshot_id=self.snapshot,
            )
            entry["fresh_v1"] = record
            if combo:
                record["scores"] = {
                    "prior": entry["score"],
                    "e2": self.scores[key]["e2"],
                    "standalone_agnostic": record["tenths"] / 10,
                }
                record["ranks"] = {}
        if combo:
            for name in METHODS:
                ordered = sorted(
                    entries,
                    key=lambda e: (-e["fresh_v1"]["scores"][name], e["combo_id"]),
                )
                for i, e in enumerate(ordered, 1):
                    e["fresh_v1"]["ranks"][name] = i

    def verify_pair_sources(self, entries, evidence):
        """Check the actual copies against the original input before any write.

        A ranking and its scores can agree with each other and still differ
        from the source. Check the digest again because the input is mutable.
        """
        if sha256_json(evidence) != self.digest:
            raise ValueError("changed trial source")
        for entry in entries:
            source = evidence["scores"].get(entry["combo_id"])
            data = entry.get("fresh_v1", {})
            if (
                not source
                or data.get("input_sha256") != self.digest
                or source["members"] != entry["atom_ids"]
                or (self.screen and source.get("p_great") != data["selection"]["p_great"])
                or source["e2"] != data.get("scores", {}).get("e2")
                or source["rubric"]
                != {k: data.get("features", {}).get("tier2_" + k) for k in RUBRIC}
            ):
                raise ValueError("changed pair forecast source")


def is_control(card):
    """Conservatively separate any control evidence in descriptive reports."""
    return bool(card.get("match")) or "matched_random_control" in (
        card.get("generator"),
        card.get("acquisition_arm"),
    )


def _check_bindings(cards):
    """Reject mixed roles and copied priors even when quota and order checks pass."""
    for card in cards:
        control = card.get("generator") == "matched_random_control"
        drawn_control = card.get("acquisition_arm") == "matched_random_control"
        if control != drawn_control or control != bool(card.get("match")):
            raise ValueError("inconsistent combination control role")
        arm = card.get("acquisition_arm")
        if arm in PAIR_QUOTAS and not control:
            prefix = "G1_" if arm == "G1" else arm
            if not (card.get("generator") or "").startswith(prefix):
                raise ValueError("inconsistent combination acquisition arm")
        prior = card.get("predictions", {}).get("M_combo_prior_v1", {})
        if "member_test_v1" in card:
            copied = card["member_test_v1"]["prior"]["score"]
            if (
                control
                or type(copied) not in (int, float)
                or copied != prior.get("utility_score")
            ):
                raise ValueError("changed member comparison prior")
        if "fresh_v1" in card:
            data = card["fresh_v1"]
            score = data.get("scores", {}).get("prior")
            rank = data.get("ranks", {}).get("prior")
            if (
                type(score) not in (int, float)
                or type(rank) is not int
                or score != prior.get("utility_score")
                or rank != prior.get("rank_in_universe")
            ):
                raise ValueError("changed original combination prior")


def validate(cards, batch):
    if batch == 2:
        _check_bindings(cards)
    if not any("fresh_v1" in c for c in cards):
        return False
    if not all("fresh_v1" in c for c in cards):
        raise ValueError("partial trial")
    data = [c["fresh_v1"] for c in cards]
    if (
        len({(d["input_sha256"], d["snapshot_id"], d["grader_sha256"]) for d in data})
        != 1
        or sum(x["exception"] for x in data) > 2
    ):
        raise ValueError("changed trial or exception budget")
    for c, d in zip(cards, data, strict=True):
        if (
            d["tenths"] is not None
            and tenths({k: d["features"]["tier2_" + k] for k in RUBRIC}) != d["tenths"]
        ):
            raise ValueError("changed rubric")
        if d["exception"] and not 135 <= d["tenths"] <= 160:
            raise ValueError("exception below rubric threshold")
        if batch == 2 and (
            len(c["atom_ids"]) != 2
            or set(d["scores"]) != set(METHODS)
            or d["scores"]["standalone_agnostic"] != d["tenths"] / 10
            or not all(
                type(v) in (int, float) and math.isfinite(v)
                for v in d["scores"].values()
            )
            or not 0 <= d["scores"]["e2"] <= 1
            or set(d["ranks"]) != set(METHODS)
            or not all(type(v) is int for v in d["ranks"].values())
        ):
            raise ValueError("incomplete same-pair trial")
    if any("selection" in d for d in data):
        from .competitive import check_slate

        if not all("selection" in d for d in data):
            raise ValueError("incomplete selection evidence")
        check_slate(cards, batch)
    if batch == 2:
        for name in METHODS:
            ordered = sorted(
                cards, key=lambda c: (-c["fresh_v1"]["scores"][name], c["target_key"])
            )
            if [c["fresh_v1"]["ranks"][name] for c in ordered] != list(
                range(1, len(cards) + 1)
            ):
                raise ValueError("changed trial ranks")
    return True


def report(rows):
    """Score only after the normal bound grade reader and display checks."""
    if not validate([c for c, g in rows], 2):
        raise ValueError("missing trial records")

    def metrics(group):
        result = {"n": len(group), "counts": dict(Counter(g for c, g in group))}
        great = {c["target_key"] for c, g in group if g == "great"}
        if group and "selection" in group[0][0]["fresh_v1"]:
            from .competitive import GREAT_FLOOR

            observed = [int(g == "great") for c, g in group]
            probabilities = [c["fresh_v1"]["selection"]["p_great"] for c, g in group]
            called = [p >= GREAT_FLOOR for p in probabilities]
            hits = sum(y for y, call in zip(observed, called, strict=True) if call)
            result["great_forecast"] = {
                "threshold": GREAT_FLOOR,
                "calls": sum(called),
                "hits": hits,
                "precision": hits / sum(called) if any(called) else None,
                "recall": hits / len(great) if great else None,
                "auc": _roc_auc(observed, probabilities) if 0 < len(great) < len(group) else None,
            }
        picks = {}
        rankings = {}
        for name in METHODS:
            order = sorted(group, key=lambda pair: pair[0]["fresh_v1"]["ranks"][name])
            ordered = [(g, c["fresh_v1"]["scores"][name]) for c, g in order]
            rankings[name] = [
                (c["target_key"], c["fresh_v1"]["scores"][name]) for c, _ in order
            ]
            gk = [(g, s) for g, s in ordered if g in {"great", "keep"}]
            result[name] = dict(
                great_auc=_roc_auc(
                    [int(g == "great") for g, s in ordered], [s for g, s in ordered]
                ),
                playable_auc=_roc_auc(
                    [int(g in {"great", "keep"}) for g, s in ordered],
                    [s for g, s in ordered],
                ),
                great_keep_auc=_roc_auc(
                    [int(g == "great") for g, s in gk], [s for g, s in gk]
                ),
                distinct_scores=len({s for g, s in ordered}),
                judged_order=judged_prefixes(ordered),
            )
            picks[name] = {c["target_key"] for c, g in order[:20]}
            if len(group) >= 20:
                hit = len(picks[name] & great)
                cutoff = result[name]["judged_order"]["cutoffs"]["20"]
                result[name].update(
                    top20_great_range=cutoff["great_cutoff_range"],
                    top20_tied=(
                        ordered[19][1] == ordered[20][1] if len(group) > 20 else False
                    ),
                    top20=dict(Counter(g for g, _ in ordered[:20])),
                    precision_at_20=hit / 20,
                    recall_at_20=hit / len(great) if great else None,
                )
        result["paired_yield"] = paired_yield(
            {c["target_key"]: grade for c, grade in group}, rankings
        )
        result["top20_vs_prior"] = {}
        if len(group) < 20:
            return result
        for method in METHODS[1:]:
            # Preserve the original A/B ordering for earlier readers. Explicit
            # challenger numbers prevent a negative A-minus-B being read as a loss.
            comparison = exact_discordant_permutation_test(
                picks["prior"], picks[method], great
            )
            comparison.update(
                method_a="prior",
                method_b=method,
                delta_direction="prior_minus_challenger",
                challenger_minus_prior=-comparison["delta_great"],
                p_prior_greater=comparison["p_value_one_sided"],
                p_challenger_greater=comparison["p_value_lower_tail"],
            )
            # The exact tails condition on the actual frozen picks. A key
            # tie-break can change them even with identical model scores.
            lo, hi = result[method]["top20_great_range"]
            prior_lo, prior_hi = result["prior"]["top20_great_range"]
            comparison.update(
                challenger_great_range=[lo, hi],
                prior_great_range=[prior_lo, prior_hi],
                challenger_minus_prior_bounds=[lo - prior_hi, hi - prior_lo],
                cutoff_tie_sensitive=(
                    result["prior"]["top20_tied"] or result[method]["top20_tied"]
                ),
            )
            result["top20_vs_prior"][method] = comparison
        return result

    return {
        "model_only": metrics([(c, g) for c, g in rows if not is_control(c)]),
        "all_including_controls": metrics(rows),
    }
