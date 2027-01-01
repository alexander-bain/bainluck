"""Shared Discover LLM profile view helper usable from both utils and tasks (#14919, #1808)."""

from __future__ import annotations

import re
from typing import Any, Iterable

from app.utils.cu_junk_flags import cu_junk_flags

DISCOVER_LLM_METADATA_KEY = "discover_llm"
DISCOVER_LLM_SCHEMA_VERSION = 1
CU_V2_SCHEMA_VERSION = 2

_V2_BREADTH_TO_AUDIENCE_SCOPE = {
    5: "broad",
    4: "mainstream",
    3: "mainstream",
    2: "niche",
    1: "niche",
}


def clean_profile_string_list(
    value: Any, *, max_items: int = 8, max_len: int = 60
) -> list[str]:
    """Normalize a list of short profile tags or entity names."""
    if not isinstance(value, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        token = re.sub(r"\s+", " ", item.strip().lower())
        token = re.sub(r"[^a-z0-9 &'/:._-]", "", token)
        if not token or token in seen:
            continue
        seen.add(token)
        cleaned.append(token[:max_len])
        if len(cleaned) >= max_items:
            break
    return cleaned


def coerce_v2_rating(value: Any) -> int | None:
    """Coerce a v2 1-5 rating (stakes/breadth/oddity) or return None."""
    try:
        rating = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return max(1, min(5, rating))


def get_discover_llm_metadata(
    market_metadata: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Return raw schema_version=1 Discover LLM profile dict when present."""
    if not isinstance(market_metadata, dict):
        return None
    metadata = market_metadata.get(DISCOVER_LLM_METADATA_KEY)
    if not isinstance(metadata, dict):
        return None
    if metadata.get("schema_version") != DISCOVER_LLM_SCHEMA_VERSION:
        return None
    return metadata


def get_cu_v2_profile(
    market_metadata: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Return raw CU v2 (schema_version=2) profile dict when present."""
    if not isinstance(market_metadata, dict):
        return None
    metadata = market_metadata.get(DISCOVER_LLM_METADATA_KEY)
    if not isinstance(metadata, dict):
        return None
    if metadata.get("schema_version") != CU_V2_SCHEMA_VERSION:
        return None
    return metadata


def v2_profile_as_v1_shape(profile: dict[str, Any]) -> dict[str, Any]:
    """Adapt a CU v2 profile to the shared v1 consumer view (#1808)."""
    stakes = coerce_v2_rating(profile.get("stakes"))
    breadth = coerce_v2_rating(profile.get("breadth"))
    if stakes is not None and breadth is not None:
        salience_score = (stakes + breadth + 1) // 2
    else:
        salience_score = stakes if stakes is not None else breadth
        if salience_score is None:
            salience_score = 3
    salience_score = max(1, min(5, salience_score))

    geography = profile.get("geography")
    if isinstance(geography, str) and geography.strip().lower() == "local":
        audience_scope = "local"
    elif breadth is not None:
        audience_scope = _V2_BREADTH_TO_AUDIENCE_SCOPE[breadth]
    else:
        audience_scope = "broad"

    # A profile stored with a list field that is not a list (``"entities": true``)
    # raised here and took the read of every market beside it along (#11042). The
    # writer now refuses such a profile; one stored earlier reads as having none.
    entities = profile.get("entities") if isinstance(profile.get("entities"), list) else []
    hook_facts = profile.get("hook_facts") if isinstance(profile.get("hook_facts"), list) else []
    entity_names: list[Any] = []
    for entity in entities:
        if isinstance(entity, dict):
            entity_names.append(entity.get("name"))
        else:
            entity_names.append(entity)

    arc = profile.get("arc")
    archetype = arc if isinstance(arc, str) and arc and arc != "none" else "other"

    why_interesting = ""
    for fact in hook_facts:
        if isinstance(fact, dict) and str(fact.get("text") or "").strip():
            why_interesting = str(fact["text"]).strip()[:240]
            break

    return {
        "schema_version": DISCOVER_LLM_SCHEMA_VERSION,
        "adapted_from_schema_version": CU_V2_SCHEMA_VERSION,
        "generated_at": profile.get("generated_at"),
        "model": profile.get("model"),
        "topic": profile.get("topic"),
        "subtopic": profile.get("subtopic"),
        "archetype": archetype,
        "audience_scope": audience_scope,
        "salience_score": salience_score,
        "entities": clean_profile_string_list(entity_names, max_items=8),
        "junk_flags": clean_profile_string_list(profile.get("junk_flags"), max_items=6),
        "comparison_axes": [],
        "why_interesting": why_interesting,
    }


def get_discover_llm_view(
    market_metadata: dict[str, Any] | None,
    *,
    outcome_names: Iterable[str | None] = (),
) -> dict[str, Any] | None:
    """Return unified v1-shaped Discover LLM profile across v1 and CU v2 writers."""
    if not isinstance(market_metadata, dict):
        return None
    metadata = market_metadata.get(DISCOVER_LLM_METADATA_KEY)
    if not isinstance(metadata, dict):
        return None
    version = metadata.get("schema_version")
    if version == DISCOVER_LLM_SCHEMA_VERSION:
        return metadata
    if version == CU_V2_SCHEMA_VERSION:
        view = v2_profile_as_v1_shape(metadata)
        view["junk_flags"] = cu_junk_flags(outcome_names, view["junk_flags"])
        return view
    return None
