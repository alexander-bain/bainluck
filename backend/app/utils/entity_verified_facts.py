"""Provenance-checked Entity-Fact graph helpers & cross-world shared-fact duels.

Pure module: zero database, network, or LLM imports. Implements the two-tier
curated fact contract for ``Entity.entity_metadata["verified_facts"]``:

- **Tier 1 (partition & bridge facts):** eligible for BOTH full-field
  ``group_by_fact`` sums (when unknown probability mass <= 1%) and 1-vs-1
  cross-world shared-fact duels.
- **Tier 2 (sparse duel-only facts):** eligible ONLY for 1-vs-1 cross-world
  duels where only the two matched entities need verified citations; refused
  for full-field sums so partial coverage can never distort a total.

Every stored fact requires an authoritative source (``wikidata``, ``espn``, or
``official_roster``) and a non-empty ``source_id``. Model-inferred facts and
sensitive personal attributes are rejected unconditionally.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Mapping, Optional, Sequence

from app.utils.guess_rodeo_card_kinds import (
    ALLOWED_GROUP_FACT_KEYS,
    FORBIDDEN_PERSON_FACT_KEYS,
    _DISALLOWED_FACT_SOURCE_TYPES,
    context_line_faults,
    fold_label,
    may_be_same_name,
    name_parts,
)
from app.utils.guess_rodeo_rules import is_dealable

APPROVED_FACT_SOURCES: frozenset[str] = frozenset(
    {"wikidata", "espn", "official_roster"}
)

TIER1_PARTITION_AND_BRIDGE_FACTS: frozenset[str] = ALLOWED_GROUP_FACT_KEYS | frozenset(
    {"country", "home_state", "birth_metro", "alma_mater"}
)

TIER2_SPARSE_DUEL_ONLY_FACTS: frozenset[str] = frozenset(
    {"handedness", "career_titles_zero"}
)

ALL_VERIFIED_FACT_KEYS: frozenset[str] = (
    TIER1_PARTITION_AND_BRIDGE_FACTS | TIER2_SPARSE_DUEL_ONLY_FACTS
)

# Lower number = more surprising / fun as a cross-world shared-fact bridge.
_DUEL_FACT_PRIORITY: dict[str, int] = {
    "birth_metro": 0,
    "handedness": 1,
    "alma_mater": 2,
    "career_titles_zero": 3,
    "home_state": 4,
    "country": 5,
    "age_dob": 6,
    "conference": 7,
    "division": 8,
    "party": 9,
    "office_held": 10,
    "gender": 11,
    "nickname_not_plural": 12,
}


def _normalize_fact_key(fact_key: str) -> str:
    return str(fact_key or "").strip().lower()


def _extract_verified_fact_record(
    entity_metadata: Mapping[str, Any] | None,
    fact_key: str,
    *,
    for_full_field_sum: bool = True,
) -> Optional[dict[str, str]]:
    """Validate and return a normalized ``{value, source, source_id}`` record."""
    if not isinstance(entity_metadata, Mapping):
        return None
    norm_key = _normalize_fact_key(fact_key)
    if not norm_key or norm_key in FORBIDDEN_PERSON_FACT_KEYS:
        return None
    if for_full_field_sum:
        if norm_key not in TIER1_PARTITION_AND_BRIDGE_FACTS:
            return None
    elif norm_key not in ALL_VERIFIED_FACT_KEYS:
        return None

    verified_map = entity_metadata.get("verified_facts")
    if not isinstance(verified_map, Mapping):
        return None
    raw = verified_map.get(norm_key)
    if not isinstance(raw, Mapping):
        return None

    source = str(raw.get("source") or "").strip().lower()
    if not source or source in _DISALLOWED_FACT_SOURCE_TYPES:
        return None
    if source not in APPROVED_FACT_SOURCES:
        return None

    source_id = str(raw.get("source_id") or "").strip()
    if not source_id:
        return None

    value = str(raw.get("value") or "").strip()
    if not value:
        return None

    result = {
        "value": value,
        "source": source,
        "source_id": source_id,
    }
    prop_id = str(raw.get("property_id") or "").strip()
    if prop_id:
        result["property_id"] = prop_id
    place_id = str(raw.get("place_id") or "").strip()
    if place_id:
        result["place_id"] = place_id
    return result


def resolve_verified_entity_fact(
    entity_metadata: Mapping[str, Any] | None,
    fact_key: str,
    *,
    for_full_field_sum: bool = True,
) -> Optional[str]:
    """Return the verified value string for ``fact_key``, or ``None`` if unverified/ineligible."""
    record = _extract_verified_fact_record(
        entity_metadata,
        fact_key,
        for_full_field_sum=for_full_field_sum,
    )
    return record["value"] if record is not None else None


def make_outcome_fact_resolver(
    entity_metadata_by_outcome_id: Mapping[int, Mapping[str, Any]],
    *,
    for_full_field_sum: bool = True,
) -> Callable[[Any, str], Optional[str]]:
    """Return a resolver compatible with ``compute_group_by_fact``."""

    def _resolve(outcome: Any, fact_key: str) -> Optional[str]:
        oid_raw = (
            outcome.get("id")
            if isinstance(outcome, Mapping)
            else getattr(outcome, "id", None)
        )
        if oid_raw is None:
            return None
        try:
            oid = int(oid_raw)
        except (TypeError, ValueError):
            return None
        meta = entity_metadata_by_outcome_id.get(oid)
        return resolve_verified_entity_fact(
            meta, fact_key, for_full_field_sum=for_full_field_sum
        )

    return _resolve


def _format_shared_fact_hook(fact_key: str, value: str) -> str:
    """Format a plain-English, copy-ban-clean bridge hook for a 1-vs-1 duel."""
    v = value.strip()
    low = v.casefold()
    if fact_key == "birth_metro":
        return f"Both born in {v}"
    if fact_key == "home_state":
        return f"Both from {v}"
    if fact_key == "country":
        return f"Both represent {v}"
    if fact_key == "alma_mater":
        return f"Both {v} alums"
    if fact_key == "handedness":
        if low in {"left", "left-handed", "lefty"}:
            return "Both left-handed"
        if low in {"right", "right-handed"}:
            return "Both right-handed"
        return f"Both share {v} handedness"
    if fact_key == "career_titles_zero":
        return "Both still chasing a first major title"
    if fact_key == "conference":
        return f"Both in the {v} conference"
    if fact_key == "division":
        return f"Both in the {v} division"
    if fact_key == "party":
        return f"Both {v} contenders"
    if fact_key == "office_held":
        return f"Both served as {v}"
    if fact_key == "gender":
        return f"Both listed as {v}"
    return f"Shared verified trait: {v}"


@dataclass(frozen=True)
class CrossWorldCandidate:
    market_id: int
    outcome_id: int
    entity_id: int
    entity_name: str
    topic: str
    prompt: str
    percent: int
    entity_metadata: Mapping[str, Any]


@dataclass(frozen=True)
class CrossWorldFactDuel:
    fact_key: str
    fact_value: str
    hook: str
    side_a: CrossWorldCandidate
    side_b: CrossWorldCandidate
    gap_rp: int
    higher_side: str
    sources: dict[str, dict[str, str]]


# "Eastern" in one league says nothing about "Eastern" in another.
_LEAGUE_LOCAL_FACT_KEYS: frozenset[str] = frozenset({"conference", "division"})
_NO_TITLES_VALUES: frozenset[str] = frozenset({"0", "zero", "none", "true", "yes"})
_EMPTY_VALUES: frozenset[str] = frozenset(
    {"", "-", "none", "null", "unknown", "n/a", "na", "tbd", "other"}
)


_ONE_WORLD: dict[str, str] = {
    "american football": "football",
    "ice hockey": "hockey",
    "entertainment": "awards",
}


def _world(topic: str) -> str:
    world = re.sub(r"[\s_-]+", " ", fold_label(topic)).strip()
    return _ONE_WORLD.get(world, world)


def _identity_ids(metadata: Mapping[str, Any]) -> set[str]:
    """Wikidata item ids of the entity itself. Roster ids are only unique per roster."""
    facts = metadata.get("verified_facts") if isinstance(metadata, Mapping) else None
    if not isinstance(facts, Mapping):
        return set()
    return {
        str(fact.get("source_id") or "").strip()
        for fact in facts.values()
        if isinstance(fact, Mapping)
        and str(fact.get("source") or "").strip().lower() == "wikidata"
    } - {""}


def _same_entity(a: CrossWorldCandidate, b: CrossWorldCandidate) -> bool:
    """One person or club can sit in two worlds under two seed ids."""
    return (
        a.entity_id == b.entity_id
        or may_be_same_name(name_parts(a.entity_name), name_parts(b.entity_name))
        or bool(_identity_ids(a.entity_metadata) & _identity_ids(b.entity_metadata))
    )


def _bridges_worlds(fact_key: str, value: str, entity_name: str) -> bool:
    """Whether this entity's fact can honestly be shared with someone in another world."""
    if fact_key in _LEAGUE_LOCAL_FACT_KEYS:
        return False
    if fact_key == "career_titles_zero":
        return value.casefold() in _NO_TITLES_VALUES
    if fold_label(value) in _EMPTY_VALUES:
        return False
    return fold_label(value) != fold_label(entity_name)


def propose_cross_world_shared_fact_duels(
    candidates: Sequence[CrossWorldCandidate],
    *,
    max_gap_rp: int = 25,
    min_gap_rp: int = 3,
    limit: int = 20,
    accept: Optional[Callable[[CrossWorldFactDuel], bool]] = None,
) -> list[CrossWorldFactDuel]:
    """Pair dealable contenders from different domains sharing a verified Tier-1 or Tier-2 fact.

    No statistical independence assumption is needed: each duel compares the
    two marginal probabilities directly (which side has the higher chance).

    Facts are tried strongest hook first. ``accept`` may refuse a finished duel,
    and the pair then stays free for its next shared fact or market.
    """
    if limit <= 0 or min_gap_rp < 1 or max_gap_rp < min_gap_rp:
        return []

    eligible = [
        c
        for c in candidates
        if is_dealable(int(c.percent))
        and c.topic.strip()
        and c.entity_name.strip()
        and c.prompt.strip()
    ]

    # Index eligible candidates by (fact_key, normalized_value).
    # A place id keeps two towns with one name apart.
    buckets: dict[
        tuple[str, str, str], list[tuple[CrossWorldCandidate, dict[str, str]]]
    ] = {}
    for cand in eligible:
        for fact_key in sorted(ALL_VERIFIED_FACT_KEYS):
            rec = _extract_verified_fact_record(
                cand.entity_metadata,
                fact_key,
                for_full_field_sum=False,
            )
            if rec is None or not _bridges_worlds(
                fact_key, rec["value"], cand.entity_name
            ):
                continue
            bucket_key = (fact_key, rec["value"].casefold(), rec.get("place_id", ""))
            buckets.setdefault(bucket_key, []).append((cand, rec))

    proposals: list[tuple[tuple[int, int, int, int], CrossWorldFactDuel]] = []
    seen_entity_pairs: set[tuple[int, int]] = set()

    ordered = sorted(
        buckets.items(), key=lambda kv: _DUEL_FACT_PRIORITY.get(kv[0][0], 99)
    )
    for (fact_key, _norm_val, _place), members in ordered:
        if len(members) < 2:
            continue
        for i in range(len(members)):
            cand_a, rec_a = members[i]
            for j in range(i + 1, len(members)):
                cand_b, rec_b = members[j]
                if cand_a.market_id == cand_b.market_id:
                    continue
                if _world(cand_a.topic) == _world(cand_b.topic):
                    continue
                gap = abs(int(cand_a.percent) - int(cand_b.percent))
                if gap < min_gap_rp or gap > max_gap_rp or _same_entity(cand_a, cand_b):
                    continue

                epair = (
                    min(int(cand_a.entity_id), int(cand_b.entity_id)),
                    max(int(cand_a.entity_id), int(cand_b.entity_id)),
                )
                if epair in seen_entity_pairs:
                    continue

                hook = _format_shared_fact_hook(fact_key, rec_a["value"])
                hook_faults = context_line_faults(
                    hook,
                    card_kind="one_of_two",
                    answer=None,
                    component_percents=(int(cand_a.percent), int(cand_b.percent)),
                    allowed_numbers=(),
                )
                if hook_faults:
                    continue

                higher = "a" if int(cand_a.percent) > int(cand_b.percent) else "b"
                duel = CrossWorldFactDuel(
                    fact_key=fact_key,
                    fact_value=rec_a["value"],
                    hook=hook,
                    side_a=cand_a,
                    side_b=cand_b,
                    gap_rp=gap,
                    higher_side=higher,
                    sources={
                        "a": rec_a,
                        "b": rec_b,
                    },
                )
                if accept is not None and not accept(duel):
                    continue
                seen_entity_pairs.add(epair)
                # Prefer surprising Tier-1/Tier-2 hooks and tighter suspenseful gaps (~8-12 pts).
                rank_key = (
                    _DUEL_FACT_PRIORITY.get(fact_key, 99),
                    abs(gap - 10),
                    epair[0],
                    epair[1],
                )
                proposals.append((rank_key, duel))

    proposals.sort(key=lambda item: item[0])
    return [duel for _, duel in proposals[:limit]]
