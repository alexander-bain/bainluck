"""Choice 1 offline exclusions for the entire seven-panel comparison.

Use an independently pinned, ungraded projection. ``catalog`` contains one
row per historical revision (including unavailable connectors). ``current``
contains the proposed members with their original catalog identities. Each
row needs all five structural keys, primary_entity and an explicit list of
secondary_entities, even when empty. Supply the exact holdout as ``sealed``
rows with just the structural keys. Never infer prior human exposure from a
holdout name or from a local bank.

``offers`` contains one row per actual offer with version, offer_id and
atom_ids, even for an unanswered offer. Retain receipt-time story_cluster_ids
and entity_keys in member order when present. Supply both Arena endpoints
(card_a_id, card_b_id) per duel_id and both structural comparison tables.
If W10 never ran, include an independently verified absence in empty_versions
instead of substituting the local bank. The caller verifies source completeness
and first-offer timing independently. A zero count cannot establish either,
current eligibility, active-game clearance, or permission to import.

Run python -m tools.research_loop.offer_crosswalk MANIFEST_PIN CROSSWALK_PIN
with a JSON object containing manifest and crosswalk on stdin. Supply the
unwrapped manifest and include its manifest_pin in the crosswalk. Exit 1
indicates overlaps, 2 missing or inconsistent evidence. Exit 0 is limited
to this structural check. The CLI checks known lower bounds from the
December inventory. The diagnostic counts remain useful on smaller inputs.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from typing import Any

from .contract_keys import comparison_keys, contract_keys
from .exposure import choice_identity
from .grade_checks import _unique_keys
from .real_wave_adapter import WAVES, Closure
from .schema import sha256_json
from .split_guard import subject_keys

Row = dict[str, Any]
_VERSIONS = {f"w{i}" for i in range(1, 11)} | {"w7b"}
_STRUCTURAL = (
    "atom_id",
    "story_cluster_id",
    "twin_equivalence_id",
    "entailment_group_id",
)


def _check(ok: bool) -> None:
    if not ok:
        raise ValueError("incomplete or inconsistent offer crosswalk")


def _key(value: Any) -> str:
    _check(isinstance(value, str) and bool(value) and value.strip() == value)
    return value


def _id(value: Any) -> str:
    return str(value) if type(value) is int else _key(value)


def _rows(data: Row, field: str) -> list[Row]:
    rows = data.get(field)
    _check(
        isinstance(rows, list) and bool(rows) and all(isinstance(r, dict) for r in rows)
    )
    return rows


def _aliases(value: Any) -> set[str]:
    aliases = subject_keys(_key(value))
    _check(bool(aliases) and "unknown" not in aliases)
    return aliases


def _subjects(row: Row, aliases: Closure) -> set[str]:
    """Join equivalent primary names across revisions, never co-mentioned people."""
    secondary = row.get("secondary_entities")
    _check(isinstance(secondary, list))
    primary = [row.get("primary_entity")]
    for field in (
        "sem__primary_entity",
        "subject",
        "entity_key",
        "entity_key_struct",
        "alias_subject_id",
        "normalized_subject_key",
    ):
        if row.get(field) is not None:
            primary.append(row[field])
    tags: set[str] = set()
    # Every value for one primary subject is an exclusion alias. Each
    # secondary subject may have its own aliases, but is a distinct person.
    others = [*secondary]
    for field in ("secondary_entity", "sem__secondary_entity"):
        if row.get(field) is not None:
            others.append(row[field])
    for person in [primary, *([v] for v in others)]:
        names = {tag for value in person for tag in _aliases(value)}
        aliases.join([("subject", name) for name in names])
        tags.update(names)
    return tags


def _contract(row: Row) -> tuple[str, str]:
    return _key(row.get("source")).casefold(), _key(row.get("external_id"))


def _link(graph: Closure, row: Row) -> None:
    # Preserve typed namespaces and exact external identifiers. A name alone
    # must never join two components in the holdout graph.
    graph.join(
        [
            *((field, _key(row.get(field))) for field in _STRUCTURAL),
            # Link both Kalshi spellings without counting aliases as extra
            # sealed inventory in the coverage check.
            *(("source", sha256_json(key)) for key in contract_keys(*_contract(row))),
        ]
    )


def _history(
    data: Row, catalog: list[Row], graph: Closure, aliases: Closure
) -> tuple[set[str], set[str]]:
    shown: set[str] = set()
    receipt_names: set[str] = set()
    receipts: set[tuple[str, str]] = set()
    for r in _rows(data, "offers"):
        receipt = (_key(r.get("version")), _key(r.get("offer_id")))
        _check(receipt not in receipts)
        receipts.add(receipt)
        ids = r.get("atom_ids")
        _check(isinstance(ids, list) and bool(ids))
        shown.update(_key(k) for k in ids)
        _check(len(set(ids)) == len(ids))
        if "entity_keys" in r:
            keys = r["entity_keys"]
            _check(isinstance(keys, list) and len(keys) == len(ids))
            for key in keys:
                tags = _aliases(key)
                aliases.join([("subject", name) for name in tags])
                receipt_names.update(tags)
        # Keep receipt-time clusters even if the catalog was relabeled.
        if "story_cluster_ids" in r:
            stories = r["story_cluster_ids"]
            _check(isinstance(stories, list) and len(stories) == len(ids))
            for atom, story in zip(ids, stories, strict=True):
                graph.join([("atom_id", atom), ("story_cluster_id", _key(story))])
    versions = {v for v, _ in receipts}
    empty = data.get("empty_versions", [])
    _check(empty in ([], ["w10"]) and versions.isdisjoint(empty))
    _check(_VERSIONS == versions.union(empty))
    arena, duels = set(), set()
    for duel in _rows(data, "arena_duels"):
        key = _key(duel.get("duel_id"))
        _check(key not in duels)
        duels.add(key)
        left, right = (_id(duel.get(f"card_{s}_id")) for s in "ab")
        _check(left != right)
        arena.update((left, right))
    choices = {_key(x.get("identity")) for x in _rows(data, "comparison_keys")}
    _check(all(re.fullmatch(r"fun:[0-9a-f]{64}", k) for k in choices))
    shown.update(_key(r.get("atom_id")) for r in _rows(data, "comparison_exposure"))
    resolved_arena, resolved_choices = set(), set()
    for row in catalog:
        venue, external = _contract(row)
        # Resolve earlier comparison hashes against historical rows only.
        for source in {row["source"], venue}:
            for key in comparison_keys(source, external):
                choice = choice_identity(key)
                if choice in choices:
                    resolved_choices.add(choice)
                    shown.add(row["atom_id"])
        if row.get("market_id") is not None and _id(row["market_id"]) in arena:
            resolved_arena.add(_id(row["market_id"]))
            shown.add(row["atom_id"])
    # Never let a proposed card itself supply missing historical evidence.
    _check(arena == resolved_arena and choices == resolved_choices)
    _check(shown <= {r["atom_id"] for r in catalog})
    return shown, receipt_names


def audit_union(
    manifest: Row, data: Row, *, manifest_pin: str, crosswalk_pin: str
) -> dict[str, int]:
    """Count suspect members and pairs privately, including every undrawn pair.

    Supply the same manifest used by verify_seven_draw. The two pins must be
    retained independently. Counts by reason overlap. No seal is produced.
    """
    _check(isinstance(manifest, dict) and isinstance(data, dict))
    _check(data.get("manifest_pin") == manifest_pin)
    _check(sha256_json(manifest) == manifest_pin and sha256_json(data) == crosswalk_pin)
    pairs = {}
    members: set[str] = set()
    for row in _rows(manifest, "forecast"):
        key = _key(row.get("key"))
        ids = row.get("members")
        _check(isinstance(ids, list) and len(ids) == 2)
        pair = {_key(k) for k in ids}
        _check(len(pair) == 2 and key not in pairs and pair.isdisjoint(members))
        pairs[key] = pair
        members.update(pair)
    mapping = manifest.get("mapping")
    _check(isinstance(mapping, dict) and len(mapping) == 90)
    drawn = {_key(k) for k in mapping.values()}
    _check(len(pairs) == 175 and len(drawn) == 90 and drawn <= pairs.keys())
    facts = manifest.get("member_facts")
    _check(isinstance(facts, dict) and facts.keys() == members)
    current = _rows(data, "current")
    sealed = _rows(data, "sealed")
    catalog = _rows(data, "catalog")
    exact = Closure()
    for row in [*sealed, *catalog, *current]:
        _link(exact, row)
    _check(len(current) == len(members) and {r["atom_id"] for r in current} == members)
    for k, fact in facts.items():
        _check(isinstance(fact, dict))
        exact.join([("atom_id", k), ("story_cluster_id", _key(fact.get("story")))])
    aliases = Closure()
    offered, receipt_names = _history(data, catalog, exact, aliases)
    # Close aliases before looking up any subject. An unavailable revision
    # may be the only link between an old name and its current spelling.
    history = [(r["atom_id"], _subjects(r, aliases)) for r in catalog]
    proposed = {r["atom_id"]: _subjects(r, aliases) for r in current}

    def canonical(tags: set[str]) -> set[str]:
        return {aliases.find(("subject", tag))[1] for tag in tags}

    def root(k: str) -> tuple[str, str]:
        return exact.find(("atom_id", k))

    reserved = {root(r["atom_id"]) for r in sealed}
    seen = {root(k) for k in offered}
    # Collect names across revisions *after* all exact links are closed.
    # Never use unrelated unoffered market names as human history.
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    for k, tags in history:
        names[root(k)].update(canonical(tags))
    exposed_names = canonical(receipt_names)
    for group in seen:
        exposed_names.update(names[group])
    held = {k for k in members if root(k) in reserved}
    repeated = {k for k in members if root(k) in seen}
    # A proposed name cannot itself establish a historical exposure. Count
    # direct subject hits separately from repeats reached via exact keys.
    subject = set()
    for k, original in proposed.items():
        tags = canonical(original)
        if not tags.isdisjoint(exposed_names):
            subject.add(k)
        names[root(k)].update(tags)
    subject.update(
        k for k in members - repeated if not names[root(k)].isdisjoint(exposed_names)
    )
    # A renamed duplicate inside the union also invalidates both positions.
    uses: dict[tuple[str, str], set[str]] = defaultdict(set)
    for k in members:
        uses[root(k)].add(k)
        for tag in names[root(k)]:
            uses[("subject", tag)].add(k)
    duplicates = {k for group in uses.values() if len(group) > 1 for k in group}
    blocked = held | repeated | subject | duplicates
    flags = {k for k, pair in pairs.items() if pair & blocked}
    return {
        "members": len(members),
        "sealed_atoms": len({r["atom_id"] for r in sealed}),
        "sealed_clusters": len({r["story_cluster_id"] for r in sealed}),
        "sealed_contracts": len({_contract(r) for r in sealed}),
        "offered_atoms": len(offered),
        "arena_duels": len(data["arena_duels"]),
        "comparison_keys": len({r["identity"] for r in data["comparison_keys"]}),
        "comparison_atoms": len({r["atom_id"] for r in data["comparison_exposure"]}),
        "holdout_members": len(held),
        "offered_identity_members": len(repeated),
        "offered_subject_members": len(subject),
        "duplicate_members": len(duplicates),
        "flagged_members": len(blocked),
        "flagged_pairs": len(flags),
        "flagged_drawn": len(flags & drawn),
    }


def _check_coverage(data: Row, counts: dict[str, int]) -> None:
    """Reject truncated projections even if someone recomputed both pins.

    These are lower bounds, not proof of completeness. The W3–9 staging
    records each bind 50 singles and 50 combinations, including both W7s.
    """
    for wave in WAVES:
        sizes = [len(r["atom_ids"]) for r in data["offers"] if r["version"] == wave]
        _check(sizes.count(1) >= 50 and sum(n > 1 for n in sizes) >= 50)
    for field, minimum in (
        ("sealed_contracts", 14534),
        ("sealed_clusters", 2297),
        ("sealed_atoms", 14534),
        ("arena_duels", 49),
        ("comparison_keys", 742),
        ("comparison_atoms", 89),
    ):
        _check(counts[field] >= minimum)


def main() -> int:
    try:
        _, manifest_pin, crosswalk_pin = sys.argv
        payload = json.load(sys.stdin, object_pairs_hook=_unique_keys)
        counts = audit_union(
            payload["manifest"],
            payload["crosswalk"],
            manifest_pin=manifest_pin,
            crosswalk_pin=crosswalk_pin,
        )
        _check_coverage(payload["crosswalk"], counts)
    except (KeyError, TypeError, ValueError, RecursionError):
        print('{"error":"invalid or incomplete evidence"}')
        return 2
    print(json.dumps(counts, sort_keys=True))
    return int(counts["flagged_pairs"] > 0)


if __name__ == "__main__":
    sys.exit(main())
