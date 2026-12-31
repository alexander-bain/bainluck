"""
Market enrichment tasks: image fetching and LLM hook descriptions.

Runs nightly to enrich FuturesMarket rows with:
1. image_url — relevant photo from Pexels API
2. hook_description — LLM-generated 1-sentence hook explaining why the market is interesting
"""

import asyncio
import hashlib
import json
import logging
import os
import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import httpx
from sqlalchemy import (
    DateTime,
    Integer,
    String,
    Text,
    bindparam,
    case,
    cast,
    column as sa_column,
    func,
    literal_column,
    or_,
    select,
    table as sa_table,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.services.llm_models import resolve_model
from app.services.llm_request import (
    JobBudget,
    LLMCallRefused,
    complete_chat,
    complete_chat_detailed,
    finished_text,
    stop_reason,
)
from app.tasks.base import get_task_session
from app.utils.discover_image_policy import (
    BLOCKED_PEXELS_PHOTO_IDS,
    is_blocked_pexels_photo,
    linked_person_market_ids,
    person_stock_veto,
)
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY
from app.utils.futures_market_snapshot import reader_change_24h  # #10248
from app.utils.image_dimensions import delivered_dimensions
from app.utils.cu_event_facts import (
    cu_event_facts,
    cu_model_geography,
    cu_unlinked_event_date,
)
from app.utils.cu_frame import (
    DROP_ABSENT as CU_FRAME_DROP_ABSENT,
    DROP_UNIT_NOT_IN_TITLE as CU_FRAME_DROP_UNIT_NOT_IN_TITLE,
    DROP_VALUE_NOT_IN_TITLE as CU_FRAME_DROP_VALUE_NOT_IN_TITLE,
    MEASURES as CU_FRAME_MEASURES,
    clean_entity_mentions,
    ground_subjects,
    is_resolved_ref,
    sanitize_cu_frame,
)
from app.utils.cu_junk_flags import cu_junk_flags
from app.utils.discover_llm_view import (
    CU_V2_SCHEMA_VERSION,
    DISCOVER_LLM_METADATA_KEY,
    DISCOVER_LLM_SCHEMA_VERSION,
    clean_profile_string_list as _clean_string_list,
    get_cu_v2_profile,
    get_discover_llm_metadata,
    get_discover_llm_view,
    v2_profile_as_v1_shape,
)

logger = logging.getLogger(__name__)

PEXELS_API_KEY = os.getenv("PEXELS_API_KEY")

# CU v2 writer revision. Bump this (NOT schema_version) to force a re-tag of
# existing schema_version=2 profiles when the writer logic changes but the
# schema shape does not. Consumers still gate on schema_version; re-tag
# freshness gates on writer_rev so a logic fix re-runs over already-tagged rows.
# rev 5 (#1809): adds the quantitative `frame` (C1) and the registry-grounded
# `subjects`/`subject_ref` (C2). Both are additive slots on the same JSONB key —
# the bump exists to re-tag rev-4 profiles, which carry neither.
#: rev 6 (#1809 step 0): the frame slot's prompt is rewritten around REJECTED
#: worked examples after a rev-5 production batch dropped 9 of 11 attempted
#: frames on the literal invariant (82%) for 1.6% coverage. The pre-diagnosis
#: was "prompt regression, not a data property"; verifying it turned up
#: something sharper — rule 6's own worked example, title "W7M" -> value "7M",
#: is REJECTED by `sanitize_cu_frame`, because "7M" is not a standalone token
#: inside "W7M". The prompt was teaching a form the validator discards.
#: `tests/test_cu_prompt_examples_match_validator.py` now runs every ACCEPTED
#: example in the prompt through the real validator, so a false teacher cannot
#: ship again.
#:
#: A rev bump is REQUIRED alongside any prompt change: `_cu_v2_needs_retag`
#: gates on it, so without the bump a re-run reports `skipped_fresh` and
#: generates nothing (CU-NEXT's named tell).
# rev 7 (#12273): numeric values, canonical measure names, window dates and
# persisted validation reasons. Unclassified markets still face the volume/tier bar.
# rev 8 (#1809): grounded aliases must be unique and compatible with the mention.
# rev 9 (#1809): use schedule-backed local game dates, state districts, and drop payout-date copies.
# rev 10 (#1809): ground election days and fixture geography, and reject settlement-day copies in sports too.
CU_WRITER_REV = 10
#: Per-run spend ceiling for ``enrich_cu_v2_profiles`` (USD).
CU_V2_COST_CAP_USD = 30.0
# How long a CU v2 profile keeps ownership of the shared key without being
# re-tagged. The v2 writer refreshes its own rows every ~24h, so this only
# fires if the v2 beat is genuinely dead — at which point v1 reclaiming the
# key is the correct outcome, not a thrash (#1808).
CU_V2_OWNERSHIP_MAX_AGE_DAYS = 30


def _json_from_llm_response(text: str) -> dict[str, Any]:
    """Parse a JSON object from common LLM response wrappers."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if not match:
            raise
        data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("LLM response must be a JSON object")
    return data


#: Profile fields stored as the model wrote them: the two every reader walks, and the
#: text ones. The rest pass through a cleaner of their own before they are stored
#: (frame, junk flags, series key, event date), or are coerced where they are read
#: (the three ratings).
_CU_V2_LIST_FIELDS = ("entities", "hook_facts")
_CU_V2_TEXT_FIELDS = ("subtopic", "geography", "story_key", "temporal", "recurrence", "arc")


def _cu_v2_answer(response: Any) -> dict[str, Any]:
    """The model's profile for one market, or a raise when it gave none (#11042).

    A reply with no content (the model refused, or sent nothing) used to be read as
    ``{}`` and written as a profile: every field blank, over whatever profile the
    market had, and fresh for a day. A blank profile is not "this market is about
    nothing"; it is a call that failed. So is a reply the model did not finish (the
    token limit, a content filter), a JSON object with no topic, the one field
    every profile has, and one whose ``entities`` or ``hook_facts`` is not a list:
    those two are stored as the model wrote them and every reader walks them, so
    ``"entities": true`` broke the read of the markets beside it. A text field that
    is not text is refused for the same reason. Each raises, the
    caller counts an error, nothing is written and the market is tried again on the
    next run. How often a model answers this way is not something the writer may
    assume: it differs by model.
    """
    stopped = stop_reason(response)
    if stopped is not None:
        raise ValueError(f"the model did not finish its profile (stopped: {stopped})")
    content = (finished_text(response) or "").strip()
    if not content:
        refused = " (it refused)" if getattr(response.choices[0].message, "refusal", None) else ""
        raise ValueError(f"the model returned no profile{refused}")
    raw = _json_from_llm_response(content)
    topic = raw.get("topic")
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("the model's answer has no topic, so it is not a profile")
    for field in _CU_V2_LIST_FIELDS:
        if raw.get(field) is not None and not isinstance(raw[field], list):
            raise ValueError(f"the model's {field} is not a list, so it is not a profile")
    for field in _CU_V2_TEXT_FIELDS:
        if raw.get(field) is not None and not isinstance(raw[field], str):
            raise ValueError(f"the model's {field} is not text, so it is not a profile")
    return raw


def _sanitize_discover_llm_metadata(
    data: dict[str, Any], *, now: datetime, model: str | None = None
) -> dict[str, Any]:
    """Keep LLM output small, typed, and safe to consume synchronously."""
    salience = data.get("salience_score", 3)
    try:
        salience_score = int(round(float(salience)))
    except (TypeError, ValueError):
        salience_score = 3
    salience_score = max(1, min(5, salience_score))

    def clean_scalar(key: str, default: str = "other", max_len: int = 50) -> str:
        raw = data.get(key)
        if not isinstance(raw, str):
            return default
        value = re.sub(r"\s+", "_", raw.strip().lower())
        value = re.sub(r"[^a-z0-9_:-]", "", value)
        return (value or default)[:max_len]

    audience_scope = clean_scalar("audience_scope", "broad")
    if audience_scope not in {"broad", "mainstream", "niche", "local", "specialist"}:
        audience_scope = "broad"

    return {
        "schema_version": DISCOVER_LLM_SCHEMA_VERSION,
        "generated_at": now.isoformat(),
        # The model that actually answered (#11042); provenance, not a constant.
        "model": model or resolve_model("discover_metadata"),
        "topic": clean_scalar("topic"),
        "subtopic": clean_scalar("subtopic"),
        "archetype": clean_scalar("archetype"),
        "audience_scope": audience_scope,
        "salience_score": salience_score,
        "entities": _clean_string_list(data.get("entities"), max_items=8),
        "junk_flags": _clean_string_list(data.get("junk_flags"), max_items=6),
        "comparison_axes": _clean_string_list(data.get("comparison_axes"), max_items=5),
        "why_interesting": str(data.get("why_interesting") or "").strip()[:240],
    }


def _discover_llm_score_adjustment(metadata: dict[str, Any] | None) -> int:
    """Deterministic score nudge from cached LLM metadata.

    Keep this bounded, but let LLM-derived low-signal labels matter enough to
    move local/niche junk out of the first-page candidate set.
    """
    if not metadata:
        return 0
    try:
        salience = int(metadata.get("salience_score") or 3)
    except (TypeError, ValueError):
        salience = 3
    salience = max(1, min(5, salience))
    adjustment = (salience - 3) * 3
    audience_scope = metadata.get("audience_scope")
    adjustment += {
        "niche": -15,
        "local": -25,
        "specialist": -20,
    }.get(audience_scope, 0)
    junk_flags = metadata.get("junk_flags") or []
    junk_penalties = {
        "local_election": -20,
        "low_tier_sports": -15,
        "minor_soccer": -15,
        "procedural_politics": -15,
        "commodity_ladder": -15,
    }
    for flag in junk_flags:
        normalized = str(flag).strip().lower().replace(" ", "_")
        adjustment += junk_penalties.get(normalized, -6)
    if metadata.get("entities"):
        adjustment += 2
    return max(-30, min(10, adjustment))


def _discover_llm_feature_tokens(metadata: dict[str, Any] | None) -> list[str]:
    """Feature tokens generated offline for swipe personalization."""
    if not metadata:
        return []
    tokens: list[str] = []
    for key in ("topic", "subtopic", "archetype", "audience_scope"):
        value = metadata.get(key)
        if isinstance(value, str) and value:
            tokens.append(f"llm_{key}:{value}")
    for entity in metadata.get("entities") or []:
        if isinstance(entity, str) and entity:
            normalized = re.sub(r"[^a-z0-9]+", "_", entity.lower()).strip("_")
            if normalized:
                tokens.append(f"llm_entity:{normalized}")
    for axis in metadata.get("comparison_axes") or []:
        if isinstance(axis, str) and axis:
            normalized = re.sub(r"[^a-z0-9]+", "_", axis.lower()).strip("_")
            if normalized:
                tokens.append(f"llm_axis:{normalized}")
    return tokens[:20]


def _get_discover_llm_metadata(
    market_metadata: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Adapter wrapper delegating to ``app.utils.discover_llm_view.get_discover_llm_metadata``."""
    return get_discover_llm_metadata(market_metadata)


def _get_cu_v2_profile(
    market_metadata: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Adapter wrapper delegating to ``app.utils.discover_llm_view.get_cu_v2_profile``."""
    return get_cu_v2_profile(market_metadata)


def _v2_profile_as_v1_shape(profile: dict[str, Any]) -> dict[str, Any]:
    """Adapter wrapper delegating to ``app.utils.discover_llm_view.v2_profile_as_v1_shape``."""
    return v2_profile_as_v1_shape(profile)


def _get_discover_llm_view(
    market_metadata: dict[str, Any] | None,
    *,
    outcome_names: Iterable[str | None] = (),
) -> dict[str, Any] | None:
    """Adapter wrapper delegating to ``app.utils.discover_llm_view.get_discover_llm_view``."""
    return get_discover_llm_view(market_metadata, outcome_names=outcome_names)


def _cu_v2_profile_owns_key(
    market_metadata: dict[str, Any] | None,
    *,
    now: datetime,
    max_age_days: int = CU_V2_OWNERSHIP_MAX_AGE_DAYS,
) -> bool:
    """True when a CU v2 profile holds the shared key and the v1 writer must not
    overwrite it (#1808).

    v2 is NEWER than v1, not missing. The v1 accessor rejects `schema_version=2`,
    so without this gate the v1 refresh predicate read every v2 profile as absent
    and re-stamped it back to v1 — while the v2 writer re-tagged v1 back to v2 on
    its own beat, thrashing the feed's top markets between profile shapes.

    Ownership covers stale `writer_rev` profiles too, not just the current rev:
    re-tagging its own older revisions is the v2 writer's job, and letting v1
    grab them in the meantime is exactly the oscillation this closes. The single
    escape hatch is age — a v2 profile older than `max_age_days` means the v2 beat
    is dead (it refreshes its own rows every ~24h), and reclaiming an abandoned
    key is correct.
    """
    profile = _get_cu_v2_profile(market_metadata)
    if not profile:
        return False
    generated_at = profile.get("generated_at")
    if not generated_at:
        # Un-ageable, but the v2 writer's own skip predicate treats a missing
        # timestamp as "re-tag me", so it will be refreshed on the next v2 run.
        return True
    try:
        generated = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
    except ValueError:
        return True
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)
    return generated >= now - timedelta(days=max_age_days)


def _metadata_needs_discover_llm_refresh(
    market_metadata: dict[str, Any] | None,
    *,
    now: datetime,
    max_age_days: int = 30,
) -> bool:
    if _cu_v2_profile_owns_key(market_metadata, now=now):
        # #1808: a schema_version=2 blob is a NEWER profile, not a missing one.
        return False
    metadata = _get_discover_llm_metadata(market_metadata)
    if not metadata:
        return True
    generated_at = metadata.get("generated_at")
    if not generated_at:
        return True
    try:
        generated = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
    except ValueError:
        return True
    return generated < now - timedelta(days=max_age_days)


#: #4962. Only four words reach Pexels, so every slot one of these eats is an entity
#: that never gets searched for. Kalshi phrases nearly every market as a question
#: ("Will X …?"), so "will" alone was consuming a slot on 2,839 open imaged rows;
#: "Will Taylor Swift meet with Pope Leo XIV before 2027?" reached Pexels as
#: "Will Taylor Swift meet" — no Pope — and came back a competitive swimmer.
#: The words below carry no picture: they are grammar, dates, or betting lines.
_IMAGE_NOISE_WORDS = (
    r"\b(on|at|in|the|a|an|of|for|to|vs\.?|by"
    r"|will|who|what|which|when|how|does|do|did|with|before|after|from|and|not)\b"
)
_IMAGE_MONTHS = (
    r"\b(January|February|March|April|May|June|July|August"
    r"|September|October|November|December)\b"
)


def _extract_image_keywords(name: str, category: str | None) -> str:
    name = re.sub(r"\b(Winner|Over/Under|O/U|Spread|Total|Moneyline)\b", "", name, flags=re.IGNORECASE)
    name = re.sub(_IMAGE_NOISE_WORDS, " ", name, flags=re.IGNORECASE)
    name = re.sub(r"\d{4}[-/]\d{2,4}", "", name)
    name = re.sub(_IMAGE_MONTHS, " ", name, flags=re.IGNORECASE)
    # Bare numerals — a handicap (-3.5), a strike ($3,500), a day (31) — picture nothing.
    name = re.sub(r"\b\d[\d,.$]*\b", " ", name)
    name = re.sub(r"[:\-–—|()#]", " ", name)
    words = [w for w in name.split() if len(w) > 2][:4]
    if not words and category:
        words = [category]
    return " ".join(words)


#: A category that says nothing about what the picture should be. `other` is the
#: honest-empty tag (#1888) and is a word Pexels will happily search for.
_UNINFORMATIVE_CATEGORIES = frozenset({"other", "sports", "sport"})


def _category_words(category: str | None) -> str:
    """The category as SEARCH WORDS, or "" when it carries no picture.

    `llm_sport_category` is a machine token: `table_tennis`, `real_estate`. The
    underscore is ours, not a word anybody photographs, so it becomes a space.
    """
    token = (category or "").strip().lower()
    if not token or token in _UNINFORMATIVE_CATEGORIES:
        return ""
    return token.replace("_", " ")


#: #14624 (extending #10326): Pexels holds no photographs of real athletes or
#: teams — sports futures and head-to-head games alike must ask Pexels for a
#: venue or equipment phrase (court, ball, stadium, ring, trophy), never people
#: or player/team names. Multiple phrases per sport prevent every market in a
#: sport from collapsing onto one photo.
_SPORT_VENUE_EQUIPMENT_QUERIES: dict[str, tuple[str, ...]] = {
    "football": (
        "american football stadium field",
        "football turf yard lines",
        "football helmet ball",
        "football stadium lights",
    ),
    "soccer": (
        "soccer stadium pitch",
        "soccer ball grass net",
        "soccer corner flag field",
        "empty football stadium seats",
    ),
    "basketball": (
        "basketball court hoop",
        "basketball hardwood floor ball",
        "basketball arena backboard",
        "basketball net rim",
    ),
    "baseball": (
        "baseball stadium field",
        "baseball diamond mound",
        "baseball bat ball glove",
        "empty baseball ballpark",
    ),
    "hockey": (
        "ice hockey rink puck",
        "ice hockey arena ice",
        "hockey stick puck net",
        "ice rink boards",
    ),
    "tennis": (
        "tennis court ball",
        "clay tennis court net",
        "tennis racket ball court",
        "tennis stadium trophy",
    ),
    "golf": (
        "golf course green",
        "golf ball tee fairway",
        "golf flagstick putting green",
        "golf clubs course",
    ),
    "mma": (
        "mma octagon arena",
        "martial arts cage mat",
        "fighting gloves ring",
        "combat sports arena lights",
    ),
    "boxing": (
        "boxing ring gloves",
        "boxing arena ropes",
        "boxing punching bag gym",
        "championship belt ring",
    ),
    "esports": (
        "esports arena stage",
        "gaming tournament stage lights",
        "esports monitors stadium",
        "gaming trophy stage",
    ),
    "cricket": (
        "cricket stadium pitch",
        "cricket ball bat stumps",
        "cricket oval grass field",
        "cricket wicket turf",
    ),
    "racing": (
        "motorsport racetrack",
        "race track asphalt curves",
        "checkered flag racetrack",
        "motorsport pit lane",
    ),
    "f1": (
        "formula racing circuit",
        "grand prix racetrack asphalt",
        "racing track grandstand",
        "checkered flag circuit",
    ),
    "nascar": (
        "motorsport racetrack",
        "oval speedway track",
        "racing grandstands asphalt",
        "checkered flag speedway",
    ),
    "rugby": (
        "rugby pitch ball",
        "rugby stadium grass posts",
        "rugby ball turf field",
        "rugby goalposts stadium",
    ),
    "volleyball": (
        "volleyball court net",
        "volleyball ball hardwood court",
        "indoor volleyball arena",
        "volleyball net sidelines",
    ),
    "table_tennis": (
        "table tennis paddle table",
        "ping pong ball net table",
        "table tennis racket court",
        "table tennis arena",
    ),
    "sports": (
        "sports stadium trophy",
        "empty sports arena lights",
        "championship trophy cup",
        "sports stadium seats",
    ),
    "sport": (
        "sports stadium trophy",
        "empty sports arena lights",
        "championship trophy cup",
        "sports stadium seats",
    ),
}
_HEAD_TO_HEAD = re.compile(r"\s(?:vs\.?|v\.?|@)\s", re.IGNORECASE)
_PERSON_ALT_RE = re.compile(
    r"\b(?:woman|women|man|men|girl|girls|boy|boys|player|players|"
    r"athlete|athletes|people|person|persons|lady|ladies|guy|guys|"
    r"child|children|kid|kids|crowd|crowds|fan|fans|spectator|spectators|"
    r"coach|coaches|referee|referees|umpire|umpires|runner|runners|"
    r"boxer|boxers|fighter|fighters|golfer|golfers|swimmer|swimmers|"
    r"skater|skaters|cyclist|cyclists|portrait|portraits|selfie|selfies)\b",
    re.IGNORECASE,
)


def _alt_describes_person(alt: str | None) -> bool:
    """Return True when a stock photo's ``alt`` description names a person (#14624)."""
    return bool(alt and _PERSON_ALT_RE.search(alt))


def _stable_slot(seed: str, count: int) -> int:
    """Return a deterministic index in ``[0, count)`` from ``seed``."""
    if count <= 1:
        return 0
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % count


def _is_refused_image_clause(image_url_col: Any) -> Any:
    """Match rows whose stored ``image_url`` contains a blocked Pexels ID (#14624)."""
    return or_(
        *[image_url_col.like(f"%/photos/{pid}/%") for pid in sorted(BLOCKED_PEXELS_PHOTO_IDS)]
    )


def _needs_image_enrichment_clause(image_url_col: Any) -> Any:
    """Match rows missing ``image_url`` OR still storing a refused Pexels photo (#14624)."""
    return or_(image_url_col.is_(None), _is_refused_image_clause(image_url_col))


def _image_query_candidates(
    name: str,
    category: str | None,
    *,
    linked_to_game: bool = False,
    market_id: int | None = None,
) -> list[str]:
    """The Pexels queries to try for this market, best first (#4962, #10326, #14624).

    Any sports market in ``_SPORT_VENUE_EQUIPMENT_QUERIES`` (game or future)
    asks Pexels only for a deterministic venue/equipment phrase selected by
    ``market_id`` so neither team nicknames nor unlinked sports futures pull
    people stock photos, and different markets in the same sport spread across
    phrases. Non-sports categories keep the ``#4962`` category-qualified query
    first with bare name fallback.
    """
    _ = (linked_to_game, _HEAD_TO_HEAD)  # signature / regex kept compatible
    phrases = _SPORT_VENUE_EQUIPMENT_QUERIES.get((category or "").strip().lower())
    if phrases:
        idx = _stable_slot(f"sport-query:{int(market_id)}", len(phrases)) if market_id is not None else 0
        return [phrases[idx]]
    base = _extract_image_keywords(name, category)
    if not base.strip():
        return []
    words = _category_words(category)
    if not words:
        return [base]
    have = {w.lower() for w in base.split()}
    missing = [w for w in words.split() if w not in have]
    if not missing:
        return [base]
    return [f"{base} {' '.join(missing)}", base]


async def _fetch_pexels_image(
    query: str, *, market_id: int | None = None, exclude_people: bool = False
) -> tuple[str, int, int] | None:
    """Fetch landscape candidates from Pexels, skip refused photos, and pick deterministically.

    Requests 15 candidates so repeated markets in one sport do not collapse
    onto one photo: when ``market_id`` is provided, picks a deterministic slot
    from the top landscape-scored pool; otherwise picks the top-scored candidate.
    When ``exclude_people`` is True (sports queries), skips candidates whose
    ``alt`` description names a person.
    """
    if not PEXELS_API_KEY:
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://api.pexels.com/v1/search",
                params={
                    "query": query,
                    "per_page": 15,
                    "orientation": "landscape",
                    "size": "medium",
                },
                headers={"Authorization": PEXELS_API_KEY},
            )
            if resp.status_code != 200:
                logger.warning("Pexels API returned %d for query '%s'", resp.status_code, query)
                return None
            data = resp.json()
            photos = data.get("photos", [])
            if not photos:
                return None

            scored_pool: list[tuple[float, dict[str, Any], str]] = []
            allowed_photos: list[tuple[dict[str, Any], str]] = []
            for photo in photos:
                src = photo.get("src") or {}
                candidate_url = src.get("large") or src.get("medium")
                if (
                    not candidate_url
                    or is_blocked_pexels_photo(candidate_url)
                    or is_blocked_pexels_photo(photo.get("url"))
                ):
                    continue
                if exclude_people and _alt_describes_person(photo.get("alt")):
                    continue
                allowed_photos.append((photo, candidate_url))
                w = photo.get("width", 0)
                h = photo.get("height", 0)
                if w < 400 or h < 250:
                    continue
                ratio = w / max(h, 1)
                score = float(w)
                if 1.3 <= ratio <= 2.0:
                    score += 200.0
                if photo.get("alt"):
                    score += 100.0
                scored_pool.append((score, photo, candidate_url))

            if scored_pool:
                scored_pool.sort(
                    key=lambda row: (-row[0], int(row[1].get("id") or 0), row[2])
                )
                pool = [row[1] for row in scored_pool[:10]]
            elif allowed_photos:
                pool = [row[0] for row in allowed_photos[:10]]
            else:
                return None

            idx = (
                _stable_slot(f"pexels-pick:{int(market_id)}:{query}", len(pool))
                if market_id is not None
                else 0
            )
            best = pool[idx]

            url = best["src"].get("large", best["src"]["medium"])
            if not url or is_blocked_pexels_photo(url):
                return None
            return url, best.get("width") or 0, best.get("height") or 0
    except Exception as e:
        logger.error("Pexels fetch error for '%s': %s", query, e)
        return None


async def enrich_market_images(limit: int = 50):
    """Fetch images from Pexels for markets missing image_url or holding a refused photo."""
    from app.models.models import FuturesMarket

    if not PEXELS_API_KEY:
        logger.info("PEXELS_API_KEY not set — skipping image enrichment")
        return {"skipped": True}

    stats = {"fetched": 0, "found": 0, "errors": 0, "sized": 0, "requests": 0}
    # #4962: a row may now cost TWO Pexels requests (the category-qualified query
    # then the bare one), and this task's own beat asks for `limit=200` against a
    # 200 req/hr provider quota — so the PASS spends a request budget, not a row
    # budget, and the budget is exactly the number of requests this loop could
    # make before the fallback existed. A market the budget runs out on keeps
    # `image_url IS NULL` and is simply the next pass's first row (the select is
    # ordered by `volume_24h`), so nothing is skipped, only deferred.
    request_budget = limit

    async with get_task_session() as session:
        statement = (
            select(
                FuturesMarket.id,
                FuturesMarket.name,
                FuturesMarket.llm_sport_category,
                FuturesMarket.event_id,
                FuturesMarket.market_metadata[ENTITY_LINKS_METADATA_KEY].label("entity_links"),
            )
            .where(
                _needs_image_enrichment_clause(FuturesMarket.image_url),
                FuturesMarket.status == "open",
            )
            .order_by(
                case((_is_refused_image_clause(FuturesMarket.image_url), 0), else_=1),
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.id,
            )
        )
        # Skipped people stay NULL. Page past them so a popular group cannot
        # permanently crowd out every eligible row in the next pass.
        markets = []
        offset = 0
        page_size = max(100, limit)
        while len(markets) < limit:
            rows = (await session.execute(statement.offset(offset).limit(page_size))).all()
            protected = await linked_person_market_ids(
                session, {row[0]: (row[4] if len(row) > 4 else getattr(row, "entity_links", None)) for row in rows}
            )
            for row in rows:
                market_id, name, category, event_id = row[:4]
                if market_id not in protected and not person_stock_veto(name, category):
                    markets.append((market_id, name, category, event_id))
                    if len(markets) == limit:
                        break
            if len(rows) < page_size:
                break
            offset += len(rows)
        # #10090: no transaction stays open across a Pexels request. The read
        # ends here (plain tuples), and each market's write commits on its
        # own below. This loop used to commit once at the end, so every
        # written row stayed locked across every later market's request: the
        # 2026-10-29 00:58Z lock watch caught it idle in transaction 172 s,
        # holding up a market writer of the same row.
        await session.commit()

        for market_id, name, category, event_id in markets:
            if request_budget <= 0:
                break
            candidates = _image_query_candidates(
                name,
                category,
                linked_to_game=event_id is not None,
                market_id=market_id,
            )
            if not candidates:
                continue
            is_sport = (category or "").strip().lower() in _SPORT_VENUE_EQUIPMENT_QUERIES

            # #4962: the category-qualified query first, the bare name query as
            # the fallback. Stopping on the first hit means a row can only gain
            # a picture it would not have had — the second candidate IS what
            # this loop asked for before the qualifier existed.
            picked = None
            for query in candidates:
                if request_budget <= 0:
                    break
                picked = await _fetch_pexels_image(
                    query, market_id=market_id, exclude_people=is_sport
                )
                request_budget -= 1
                stats["requests"] += 1
                if picked:
                    break
            stats["fetched"] += 1

            if picked:
                url, source_w, source_h = picked
                # Record the delivered raster's true size alongside the URL.
                # Always written together: dimensions that outlive the photo
                # they describe are worse than no dimensions at all.
                delivered = delivered_dimensions(url, source_w, source_h)
                width, height = delivered if delivered else (None, None)
                if delivered:
                    stats["sized"] += 1
                await session.execute(
                    update(FuturesMarket)
                    .where(FuturesMarket.id == market_id)
                    .values(image_url=url, image_width=width, image_height=height)
                )
                await session.commit()
                stats["found"] += 1
            else:
                stats["errors"] += 1

            await asyncio.sleep(0.5)

        await session.commit()

    logger.info("Image enrichment: %s", stats)
    return stats


#: T11-1 (#5461). A loader used to live here that read the newsletter blurb corpus under
#: `app/data/`, and `enrich_market_hooks` pasted three of its sentences, sampled per
#: market, into the production prompt as "Examples of great hooks". D138 forbids exactly
#: that: the newsletters teach the SHAPE of a good description, and their prose never
#: enters production generation. The loader is gone rather than left unused, so the path
#: cannot be re-wired by accident; the examples and the criteria now live in
#: `app/utils/hook_prompt.py`, are originally authored, and are the same for every market.
#: The corpus filename is deliberately not written here — a guard scans this module for it.


def _metadata_dict(raw: Any) -> dict[str, Any]:
    """A market's stored notes as a dict, whatever shape the row holds.

    #219E: a jsonb concat once left rows holding ``[null, {"shape": {...}}]``. The object
    inside is the notes; anything else that is not an object is no notes.
    """
    if isinstance(raw, list):
        raw = next((entry for entry in raw if isinstance(entry, dict)), None)
    return dict(raw) if isinstance(raw, dict) else {}


def _stored_notes(stored):
    """SQL: the notes in this column as it is stored NOW. The two shapes of
    :func:`_metadata_dict` are the two arms of the ``CASE``."""
    empty = literal_column("'{}'::jsonb")
    first_object = func.jsonb_path_query_first(
        stored, literal_column("""'$[*] ? (@.type() == "object")'::jsonpath""")
    )
    return case(
        (func.jsonb_typeof(stored) == "object", stored),
        (func.jsonb_typeof(stored) == "array", func.coalesce(first_object, empty)),
        else_=empty,
    )


def _metadata_with(owned: dict[str, Any], *, without: str | None = None):
    """SQL: ``market_metadata`` as it is stored NOW, with this job's own keys set (#11727).

    The jobs below read their markets once and then spend minutes in LLM calls. Writing
    the whole column back from that copy lost every key another job had saved in between.
    ``without`` is an own key to drop first.
    """
    from app.models.models import FuturesMarket

    notes = _stored_notes(FuturesMarket.market_metadata)
    if without is not None:
        notes = notes.op("-")(cast(without, Text))
    return notes.op("||")(cast(owned, JSONB))


async def _drop_failed_work(session) -> None:
    """End a failed market's transaction, so that the next market can be read."""
    try:
        await session.rollback()
    except Exception:  # noqa: BLE001 — a dead connection fails the next read, counted there
        logger.debug("rollback after a failed market did not succeed", exc_info=True)


def _needs_regeneration(
    market, current_leader_name: str, current_leader_prob: float | None, now: datetime
) -> bool:
    """Check if an existing hook should be regenerated.

    Re-generates when:
    - No hook yet
    - Leader changed
    - Hook older than 24h
    - Leader probability moved >= 15pp from generation-time snapshot
    """
    from app.utils.hook_staleness import (
        CURRENT_HOOK_POLICY_VERSION,
        HOOK_PROB_METADATA_KEY,
        STALE_PROBABILITY_DELTA,
        hook_policy_version,
    )

    if not market.hook_description:
        return True
    if not market.hook_generated_at:
        return True
    # #5461: a hook written under a retired policy is suppressed at serve, so
    # leaving it out of regen would leave the card wordless until something
    # ELSE made it eligible — and the `age_hours < 24` early return below would
    # actively hold a freshly-retired hook out of the queue for a day. Markets
    # that hold citable evidence get their replacement on the next pass; the
    # rest are refused by the evidence gate and stay suppressed, which is the
    # intended outcome, not a failure of this branch.
    if hook_policy_version(market.market_metadata) < CURRENT_HOOK_POLICY_VERSION:
        return True
    age_hours = (now - market.hook_generated_at).total_seconds() / 3600
    if market.hook_leader_at_generation and market.hook_leader_at_generation != current_leader_name:
        return True
    # Check probability delta against generation-time snapshot
    if current_leader_prob is not None and isinstance(market.market_metadata, dict):
        gen_prob = market.market_metadata.get(HOOK_PROB_METADATA_KEY)
        if gen_prob is not None:
            try:
                if abs(float(current_leader_prob) - float(gen_prob)) >= STALE_PROBABILITY_DELTA:
                    return True
            except (TypeError, ValueError):
                pass
    if age_hours < 24 and market.hook_leader_at_generation == current_leader_name:
        return False
    if age_hours >= 24:
        return True
    return False


async def enrich_market_hooks(limit: int = 50):
    """Generate Polymarket-style context blurbs for markets."""
    from app.models.models import Event, FuturesMarket, FuturesOutcome
    from app.services.llm import _get_client
    from app.utils.hook_prompt import (
        accept_hook_output,
        build_hook_evidence,
        build_hook_prompt,
        should_generate_hook,
    )
    from sqlalchemy import case, or_

    client = _get_client()
    if not client:
        logger.info("OpenAI not available — skipping hook enrichment")
        return {"skipped": True}

    now = datetime.now(timezone.utc)
    stats = {
        "processed": 0,
        "generated": 0,
        "regenerated": 0,
        "skipped": 0,
        "errors": 0,
        # T11-1 (#5461), CERT-2691's repair. Two fail-closed exits, counted apart from
        # `skipped` (which means "this hook is still fresh") because they say something
        # different and a reader of these stats should not have to guess: the first is us
        # declining to ask, the second is the model declining to answer.
        "skipped_no_evidence": 0,
        "declined_no_hook": 0,
    }

    async with get_task_session() as session:
        feed_categories = [
            "politics",
            "geopolitics",
            "economics",
            "tech",
            "health",
            "entertainment",
            "weather",
        ]
        feed_category_priority = case(
            (
                FuturesMarket.llm_sport_category.in_(feed_categories),
                0,
            ),
            else_=1,
        )
        from app.utils.fun_flag import load_fun_flagged_market_ids

        fun_ids = await load_fun_flagged_market_ids(session)
        fun_priority = (
            case((FuturesMarket.id.in_(fun_ids), 0), else_=1)
            if fun_ids
            else case((FuturesMarket.id < 0, 0), else_=1)
        )
        liquidity_priority = case(
            (FuturesMarket.volume_24h >= 5_000, 0),
            else_=1,
        )

        feed_candidate_scope = or_(
            FuturesMarket.llm_sport_category.in_(feed_categories),
            FuturesMarket.volume_24h >= 5_000,
            FuturesMarket.market_tier <= 3,
            *((FuturesMarket.id.in_(fun_ids),) if fun_ids else ()),
        )

        # #5531: the candidate window holds only markets the evidence gate below
        # can pass — a linked fixture that has not started yet, the same test
        # `build_hook_evidence` applies (`should_generate_hook` refuses a
        # settlement date on its own). Without it the window was 300 null-hook
        # politics/economics rows, every one refused and never stamped, so the
        # same 300 came back first every run: production wrote 0 hooks from
        # 2026-09-13 to 2026-09-24 while 514 fixture-linked markets waited.
        has_upcoming_fixture = (
            select(Event.id)
            .where(
                Event.id == FuturesMarket.event_id,
                Event.commence_time > now,
            )
            .exists()
        )

        # Only enrich feed-shaped candidates. Do not grind through the entire
        # open-market backlog: there are tens of thousands of open markets, and
        # most should never need LLM hooks unless they become plausible Discover
        # candidates.
        result = await session.execute(
            select(FuturesMarket)
            .where(
                FuturesMarket.status == "open",
                feed_candidate_scope,
                has_upcoming_fixture,
                or_(
                    FuturesMarket.hook_description.is_(None),
                    FuturesMarket.hook_generated_at.is_(None),
                    FuturesMarket.hook_generated_at < now - timedelta(hours=24),
                ),
            )
            .order_by(
                fun_priority.asc(),
                FuturesMarket.hook_description.is_(None).desc(),
                feed_category_priority.asc(),
                liquidity_priority.asc(),
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.updated_at.desc().nullslast(),
                FuturesMarket.market_tier.asc().nullslast(),
                FuturesMarket.resolution_date.asc().nullslast(),
            )
            .limit(limit * 3)
        )
        candidates = result.scalars().all()
        # #11727: a failed market is rolled back below, which expires every object the
        # session holds (gotcha #6). Detached rows keep what they loaded.
        session.expunge_all()

        async def write_hook(market) -> None:
            outcome_result = await session.execute(
                select(
                    FuturesOutcome.name,
                    FuturesOutcome.current_probability,
                    FuturesOutcome.opening_probability,
                    FuturesOutcome.probability_change_24h,
                    FuturesOutcome.id,  # #10248 D5: `reader_change_24h` keys on it
                )
                .where(FuturesOutcome.market_id == market.id)
                .order_by(FuturesOutcome.rank.asc().nullslast(), FuturesOutcome.id.asc())
                .limit(5)
            )
            outcomes = outcome_result.all()
            if not outcomes:
                return

            leader = outcomes[0]
            leader_name = leader.name
            leader_prob = (
                float(leader.current_probability)
                if leader.current_probability is not None
                else None
            )

            if not _needs_regeneration(market, leader_name, leader_prob, now):
                stats["skipped"] += 1
                return

            was_regen = market.hook_description is not None

            # Build leaderboard context
            leaderboard_lines = []
            for i, o in enumerate(outcomes):
                prob = int((o.current_probability or 0) * 100)
                opening = int((o.opening_probability or 0) * 100) if o.opening_probability else None
                # #10248 D5: the hook copy is stored and then served, so a
                # DataGolf leg states its dated day move, never a 90 s poll delta.
                change = reader_change_24h(
                    market, o.id, o.current_probability, o.probability_change_24h
                )
                parts = [f"#{i+1} {o.name}: {prob}%"]
                if opening and abs(prob - opening) >= 3:
                    parts.append(f"(opened {opening}%)")
                if change and abs(change) >= 0.01:
                    parts.append(f"{'↑' if change > 0 else '↓'}{abs(int(change * 100))}% 24h")
                leaderboard_lines.append(" ".join(parts))

            resolve_str = ""
            if market.resolution_date:
                resolve_str = f"Resolves: {market.resolution_date.strftime('%b %d, %Y')}"

            volume_str = ""
            if market.volume_24h and market.volume_24h > 0:
                vol = market.volume_24h
                if vol >= 1_000_000:
                    volume_str = f"24h volume: ${vol/1_000_000:.1f}M"
                elif vol >= 1_000:
                    volume_str = f"24h volume: ${vol/1_000:.0f}K"

            # T11-1 (#5461), CERT-2691's required repair: the dated, sourced facts this
            # hook is allowed to state. A linked fixture's schedule is read here — one
            # extra row per candidate, only when the market is attached to an event —
            # because a kickoff is the thing that actually happens, while the venue's
            # resolution date is routinely a padded latest-possible settlement (#2644).
            event_commence_time = event_home_team = event_away_team = None
            if getattr(market, "event_id", None):
                # `Event.home_team` / `.away_team` are RELATIONSHIPS, not columns — selecting
                # them compiles to `teams.id = events.home_team_id AS anon_1` and hands back
                # booleans that read as names right up until the evidence line says
                # "True play False on Sep 13". The name columns are `*_team_name`.
                event_row = (
                    await session.execute(
                        select(
                            Event.commence_time,
                            Event.home_team_name,
                            Event.away_team_name,
                        ).where(Event.id == market.event_id)
                    )
                ).first()
                if event_row:
                    event_commence_time, event_home_team, event_away_team = event_row

            evidence = build_hook_evidence(
                market_name=market.name,
                resolution_date=market.resolution_date,
                # The venue's name is deliberately NOT passed: the standing rules forbid
                # naming a venue in the sentence, so it is never put in front of the model.
                event_commence_time=event_commence_time,
                event_home_team=event_home_team,
                event_away_team=event_away_team,
                now=now,
            )

            # FAIL CLOSED, exit 1 of 2. With no dated evidence there is nothing the model
            # could say that we could stand behind, so it is not asked. An unspent call
            # cannot invent a development; the card keeps its deterministic copy.
            if not should_generate_hook(evidence):
                stats["skipped_no_evidence"] += 1
                return

            # Originally authored examples + abstract criteria, identical for every market.
            # The retired block sampled three newsletter sentences per market, which broke
            # D138 and made the prompt irreproducible — no trace could say what a given
            # hook was generated from.
            prompt = build_hook_prompt(
                market_name=market.name,
                category=market.llm_sport_category or "general",
                leaderboard_lines=leaderboard_lines,
                resolve_str=resolve_str,
                volume_str=volume_str,
                evidence=evidence,
            )

            # #10090: end the transaction the reads above opened BEFORE the LLM
            # call, and commit each market's write before the next one's call.
            # This loop used to commit once at the end, so every hook written
            # kept its row locked across every later market's call. Commit
            # does not expire `candidates` (`expire_on_commit=False`).
            await session.commit()

            try:
                response = complete_chat(
                    "hooks", client, max_output_tokens=150, temperature=0.7,
                    messages=[{"role": "user", "content": prompt}],
                )
                # FAIL CLOSED, exit 2 of 2: the model is allowed to answer "the evidence
                # supports nothing worth saying", and that answer is honoured rather than
                # written to a card.
                hook = accept_hook_output(response.choices[0].message.content)
                if hook is None:
                    stats["declined_no_hook"] += 1
                    stats["processed"] += 1
                    return
                if "%" in hook:
                    hook = re.sub(r"\d+(\.\d+)?%", "", hook).strip()
                    hook = re.sub(r"\s{2,}", " ", hook)
                if len(hook) > 500:
                    hook = hook[:497] + "..."

                # Store generation-time probability in market_metadata
                # so serve-time staleness check can detect big probability
                # swings without a schema migration.
                from app.utils.hook_staleness import (
                    CURRENT_HOOK_POLICY_VERSION,
                    HOOK_POLICY_METADATA_KEY,
                    HOOK_PROB_METADATA_KEY,
                )

                # #5461: stamp the policy this sentence was written under, in
                # the same write as the sentence itself. Serve-time suppression
                # reads it and retires anything older (`is_hook_stale` check 0).
                # Unconditional — a hook that reaches this line was produced by
                # the current evidence-gated path by construction, and the
                # alternative (stamping only sometimes) would leave a fresh
                # current-policy hook indistinguishable from a retired one.
                own_notes = {HOOK_POLICY_METADATA_KEY: CURRENT_HOOK_POLICY_VERSION}
                if leader_prob is not None:
                    own_notes[HOOK_PROB_METADATA_KEY] = round(leader_prob, 4)

                await session.execute(
                    update(FuturesMarket)
                    .where(FuturesMarket.id == market.id)
                    .values(
                        hook_description=hook,
                        hook_generated_at=now,
                        hook_leader_at_generation=leader_name,
                        market_metadata=_metadata_with(
                            own_notes, without=HOOK_PROB_METADATA_KEY
                        ),
                    )
                )
                await session.commit()
                stats["generated"] += 1
                if was_regen:
                    stats["regenerated"] += 1
            except Exception as e:
                logger.error("Hook generation error for market %d: %s", market.id, e)
                stats["errors"] += 1
                await _drop_failed_work(session)

            stats["processed"] += 1
            await asyncio.sleep(0.3)

        for market in candidates:
            if stats["processed"] >= limit:
                break
            try:
                await write_hook(market)
            except Exception as exc:  # noqa: BLE001 — one market, not the run (#11727)
                logger.error("Hook failed for market %s: %s", market.id, exc)
                stats["errors"] += 1
                stats["processed"] += 1
                await _drop_failed_work(session)

        await session.commit()

    logger.info("Hook enrichment: %s", stats)
    return stats


async def _discover_served_market_ids(session, now: datetime) -> list[int]:
    """Return Discover-served open futures market IDs in descending score order (#14875)."""
    from app.routes.feed import _score_futures
    from app.utils.personalization import PersonalizationContext

    try:
        items = await _score_futures(
            session,
            now,
            sport_filter=None,
            ctx=PersonalizationContext(),
            my_teams_only=False,
        )
    except Exception as exc:
        logger.warning("Discover LLM served-priority lookup failed; falling back to backlog order: %s", exc)
        try:
            await session.rollback()
        except Exception as rollback_exc:
            logger.debug("Rollback after Discover LLM priority lookup failure ignored: %s", rollback_exc)
        return []

    ranked = sorted(items or (), key=lambda item: item.get("score") or 0, reverse=True)
    ordered_ids: list[int] = []
    seen: set[int] = set()
    for item in ranked:
        raw_id = (item.get("data") or {}).get("id")
        if raw_id is None:
            continue
        try:
            market_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if market_id not in seen:
            seen.add(market_id)
            ordered_ids.append(market_id)
    return ordered_ids


async def enrich_discover_llm_metadata(limit: int = 100):
    """Generate cached structured Discover metadata for feed-shaped markets."""
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.llm import _get_client
    from sqlalchemy import case, or_

    client = _get_client()
    if not client:
        logger.info("OpenAI not available - skipping Discover LLM metadata")
        return {"skipped": True}

    now = datetime.now(timezone.utc)
    stats = {
        "processed": 0,
        "generated": 0,
        "skipped_fresh": 0,
        "errors": 0,
        "estimated_input_tokens": 0,
        "estimated_output_tokens": 0,
    }

    async with get_task_session() as session:
        feed_categories = [
            "politics",
            "geopolitics",
            "economics",
            "tech",
            "health",
            "entertainment",
            "weather",
            "basketball",
            "baseball",
            "football",
            "hockey",
            "soccer",
            "golf",
        ]
        from sqlalchemy import text as _text
        from app.utils.fun_flag import load_fun_flagged_market_ids
        from app.utils.guess_rodeo_rules import RODEO_MARKET_SCAN_LIMIT

        fun_ids = await load_fun_flagged_market_ids(session)
        fun_priority = (
            case((FuturesMarket.id.in_(fun_ids), 0), else_=1)
            if fun_ids
            else case((FuturesMarket.id < 0, 0), else_=1)
        )
        open_status = "open"
        non_crypto_filter = or_(
            FuturesMarket.llm_sport_category.is_(None),
            FuturesMarket.llm_sport_category != "crypto",
        )
        rodeo_pool_ids_subq = (
            select(FuturesMarket.id)
            .where(FuturesMarket.status == open_status, non_crypto_filter)
            .order_by(
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.market_tier.asc().nullslast(),
                FuturesMarket.id.asc(),
            )
            .limit(RODEO_MARKET_SCAN_LIMIT)
        )
        feed_category_priority = case(
            (FuturesMarket.llm_sport_category.in_(feed_categories), 0),
            else_=1,
        )
        feed_candidate_scope = or_(
            FuturesMarket.llm_sport_category.in_(feed_categories),
            FuturesMarket.volume_24h >= 5_000,
            FuturesMarket.market_tier <= 3,
            *((FuturesMarket.id.in_(fun_ids),) if fun_ids else ()),
            FuturesMarket.id.in_(rodeo_pool_ids_subq),
        )

        # #14875: prioritize futures Discover is actually serving right now
        # ahead of the general volume-sorted backlog, so unprofiled first-page
        # markets are enriched before unserved higher-volume rows.
        served_ids = await _discover_served_market_ids(session, now)
        served_candidates: list[FuturesMarket] = []
        if served_ids:
            served_rank = {mid: idx for idx, mid in enumerate(served_ids)}
            served_result = await session.execute(
                select(FuturesMarket).where(
                    FuturesMarket.id.in_(served_ids),
                    FuturesMarket.status == open_status,
                    non_crypto_filter,
                )
            )
            served_candidates = sorted(
                served_result.scalars().all(),
                key=lambda m: served_rank.get(m.id, len(served_ids)),
            )

        backlog_filters = [
            FuturesMarket.status == open_status,
            feed_candidate_scope,
            non_crypto_filter,
        ]
        if served_ids:
            backlog_filters.append(FuturesMarket.id.notin_(served_ids))
        bind = getattr(session, "bind", None)
        if bind is None and hasattr(session, "get_bind"):
            try:
                bind = session.get_bind()
            except Exception:
                bind = None
        _ISO_TS_RE = (
            r"^\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
            r"T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
        )
        if getattr(getattr(bind, "dialect", None), "name", "") == "postgresql":
            # Exclude already-fresh discover_llm rows in Postgres BEFORE `.limit(limit * 4)` so
            # ranks 501..1500 in Rodeo's open-market scan are not starved behind top-500 fresh rows.
            backlog_filters.append(
                _text(
                    """
                    NOT (
                        COALESCE(market_metadata->'discover_llm'->>'schema_version', '') IN ('2', :v1_schema)
                        AND COALESCE(market_metadata->'discover_llm'->>'generated_at', '') ~ :iso_ts_re
                        AND (market_metadata->'discover_llm'->>'generated_at')::timestamptz >= :fresh_cutoff
                    )
                    """
                ).bindparams(
                    v1_schema=str(DISCOVER_LLM_SCHEMA_VERSION),
                    iso_ts_re=_ISO_TS_RE,
                    fresh_cutoff=now - timedelta(days=30),
                )
            )

        result = await session.execute(
            select(FuturesMarket)
            .where(*backlog_filters)
            .order_by(
                fun_priority.asc(),
                feed_category_priority.asc(),
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.updated_at.desc().nullslast(),
                FuturesMarket.market_tier.asc().nullslast(),
            )
            .limit(limit * 4)
        )
        backlog_candidates = result.scalars().all()
        candidates = []
        seen_candidate_ids: set[int] = set()
        for m in (*served_candidates, *backlog_candidates):
            if m.id in seen_candidate_ids:
                continue
            seen_candidate_ids.add(m.id)
            candidates.append(m)
        # #963 / gotcha #6: the per-item rollback below (on an LLM error) EXPIRES
        # every ORM object in `candidates`; the next iteration's attribute access
        # then triggers a lazy refresh on the async greenlet path ->
        # "greenlet_spawn has not been called; can't call await_only()", which
        # killed this task ~3s in (zero enrichment for 24h+). Snapshot the scalar
        # fields up front so the loop never touches a live (expirable) ORM object.
        cand_rows = [
            {
                "id": m.id,
                "market_metadata": _metadata_dict(m.market_metadata),
                "name": m.name,
                "llm_sport_category": m.llm_sport_category,
                "category": m.category,
                "source": m.source,
                "volume_24h": m.volume_24h,
                "resolution_date": m.resolution_date,
            }
            for m in candidates
        ]

        async def write_profile(market: dict[str, Any]) -> None:
            if not _metadata_needs_discover_llm_refresh(market["market_metadata"], now=now):
                stats["skipped_fresh"] += 1
                return

            outcome_result = await session.execute(
                select(
                    FuturesOutcome.name,
                    FuturesOutcome.current_probability,
                    FuturesOutcome.probability_change_24h,
                    FuturesOutcome.id,  # #10248 D5: `reader_change_24h` keys on it
                )
                .where(FuturesOutcome.market_id == market["id"])
                .order_by(FuturesOutcome.rank.asc().nullslast(), FuturesOutcome.id.asc())
                .limit(8)
            )
            outcomes = outcome_result.all()
            outcome_lines = []
            for outcome in outcomes:
                probability = int(float(outcome.current_probability or 0) * 100)
                # #10248 D5: `market` is the plain dict snapshot, which the
                # helper cannot read (it would hand back the raw value), so it
                # gets a carrier holding the two fields it dates a row by.
                movement = float(reader_change_24h(
                    SimpleNamespace(
                        source=market["source"],
                        market_metadata=market["market_metadata"],
                    ),
                    outcome.id,
                    outcome.current_probability,
                    outcome.probability_change_24h,
                ) or 0)
                movement_text = f", 24h move {movement * 100:+.1f}pp" if abs(movement) >= 0.01 else ""
                outcome_lines.append(f"- {outcome.name}: {probability}%{movement_text}")

            prompt = (
                "Classify this prediction-market card for a casual Discover feed. "
                "Return only compact JSON with keys: topic, subtopic, entities, archetype, "
                "audience_scope, salience_score, junk_flags, comparison_axes, why_interesting.\n\n"
                "Definitions:\n"
                "- salience_score: integer 1-5 for whether a normal curious person would care.\n"
                "- audience_scope: one of broad, mainstream, niche, local, specialist.\n"
                "- junk_flags: short strings for low-signal cards such as local_election, low_tier_sports, "
                "minor_soccer, procedural_politics, commodity_ladder, repetitive_bucket, thin_liquidity, "
                "stale_context. Empty if none.\n"
                "- comparison_axes: dimensions useful for game pairings, like sports_vs_music, culture, macro, election, ai_tech.\n\n"
                f"Market: {market['name']}\n"
                f"Category: {market['llm_sport_category'] or market['category'] or 'other'}\n"
                f"Source: {market['source']}\n"
                f"24h volume: {market['volume_24h'] or 0}\n"
                f"Resolution date: {market['resolution_date'].isoformat() if market['resolution_date'] else 'unknown'}\n"
                "Outcomes:\n"
                + ("\n".join(outcome_lines) if outcome_lines else "- unknown")
            )

            # #10090: end the transaction the reads above opened BEFORE the LLM
            # call, and commit each market's write before the next one's call.
            # Nothing is held while the model answers.
            await session.commit()

            try:
                result = complete_chat_detailed(
                    "discover_metadata", client, max_output_tokens=350, temperature=0.1,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                )
                response = result.response
                content = response.choices[0].message.content or "{}"
                raw = _json_from_llm_response(content)
                metadata = _sanitize_discover_llm_metadata(raw, now=now, model=result.model)
                # #14875: FuturesMarket maps `market_metadata` only (`story_key`
                # is unmapped on the ORM model; Core `update(FuturesMarket)`
                # fails every write with `Unconsumed column names: story_key`).
                await session.execute(
                    update(FuturesMarket)
                    .where(FuturesMarket.id == market["id"])
                    .values(
                        market_metadata=_metadata_with({DISCOVER_LLM_METADATA_KEY: metadata})
                    )
                )
                await session.commit()
                usage = getattr(response, "usage", None)
                if usage:
                    stats["estimated_input_tokens"] += int(getattr(usage, "prompt_tokens", 0) or 0)
                    stats["estimated_output_tokens"] += int(getattr(usage, "completion_tokens", 0) or 0)
                stats["generated"] += 1
            except Exception as exc:
                logger.warning("Discover LLM metadata failed for market %s: %s", market["id"], exc)
                stats["errors"] += 1
                await _drop_failed_work(session)

            stats["processed"] += 1
            await asyncio.sleep(0.15)

        for market in cand_rows:
            if stats["processed"] >= limit:
                break
            try:
                await write_profile(market)
            except Exception as exc:  # noqa: BLE001 — one market, not the run (#11727)
                logger.warning("Discover LLM metadata failed for market %s: %s", market["id"], exc)
                stats["errors"] += 1
                stats["processed"] += 1
                await _drop_failed_work(session)

        await session.commit()

    if stats["processed"] > 0 and stats["generated"] == 0:
        stats["terminal"] = "failed"
        stats["reason"] = "zero_generated"
    elif stats["errors"] > 0:
        stats["terminal"] = "partial"
        stats["reason"] = f"errors:{stats['errors']}/{stats['processed']}"
    else:
        stats["terminal"] = "complete"
        if stats["processed"] == 0:
            stats["reason"] = "no_stale_candidates"

    logger.info("Discover LLM metadata enrichment: %s", stats)
    return stats


async def _enrich_discover_llm_metadata_task_result(limit: int = 100) -> dict[str, Any]:
    """Run Discover LLM enrichment and ensure contract-bearing terminals for _tracked_run (#14875)."""
    result = await enrich_discover_llm_metadata(limit=limit)
    if isinstance(result, dict) and result.get("skipped") and "terminal" not in result:
        return {**result, "terminal": "skipped", "reason": "openai_unavailable"}
    return result


_CU_V2_PROMPT = """You are classifying a prediction-market card for a casual audience's Discover feed. Return ONLY valid JSON matching the schema below — no extra keys, no prose.

Market: {name}
Category hint: {category}
Source: {source}
Venue resolution date (settlement metadata): {resolution_date}
Outcomes:
{outcomes}

CLASSIFICATION RULES (apply exactly — these are corrected from graded errors):
1. temporal: recurring institutional decisions and scheduled measurements are "periodic" (Fed decisions, daily high-temperature markets, weekly tweet counts). Any "by [date]?" phrasing is "deadline" even when an event underlies it (ceasefires, IPOs). Reserve "event_tied" for a singular real-world event with its own date (a match, an election, a tournament). Do NOT over-use event_tied.
2. topic boundaries: armed-conflict / international-relations markets are "geopolitics" regardless of the countries involved (Russia–Ukraine included). "esports" means VIDEO-GAME competitions ONLY (Counter-Strike/CS2, Dota, League of Legends, Valorant, Overwatch, Rocket League, Call of Duty, StarCraft, etc.) — matches AND tournament winners (e.g. IEM Cologne) are "esports". A "X vs Y" matchup is NOT automatically esports: traditional/physical sports played by humans (tennis, table tennis, badminton, snooker, darts, cricket, soccer, basketball, etc.) are "sports" even when phrased as "Tournament: Player A vs Player B" (e.g. an ATP tennis match is "sports", never "esports"). Celebrity-business stunts (e.g. Musk/OnlyFans) are "entertainment", not economics. The category is a hint. Use the sport identified by the market and its outcomes when the category conflicts.
3. stakes = magnitude of the real-world consequence, NOT market volume: ceasefires/peace deals 4–5, pandemics 3+, an esports match 1, a celebrity tweet count 1.
4. breadth = how many ORDINARY people know/care about THIS market's specific subject — not the topic's global fame: an esports match is 1 (regardless of how popular the game is), an esports tournament winner 2, the World Cup 5.
5. oddity baseline is 1. Ordinary markets — including dramatic ones — are 1. Reserve 3+ for genuine weirdness (clavicular pregnancy 5, Musk-buys-OnlyFans 5); a 2 must be justified.
6. frame: use only what the title says. Choose a measure from {measure_vocabulary}. Use price_high for a high within a stated window and price_record_high for an all-time record. Use null for the frame when no listed measure fits. Copy a numeric threshold and its unit out of the title as standalone tokens. Copy a stated deadline into window_date, including exactly the year, month and day the title gives. A deadline year or phrase is never a threshold.
   ACCEPTED — the string is present in the title, verbatim:
     "Will X reach 13M subscribers?"   -> value "13M", unit "M"
     "Will it hit 70%?"                -> value "70",  unit "%"
     "Over 2.5 goals?"                 -> value "2.5", unit "goals"
     "Bitcoin above $100K?"            -> value "100K", unit "K"
   REJECTED — every one of these discards the whole frame, and these are the mistakes actually being made:
     13000000   for a title saying "13M"    — NEVER expand a magnitude suffix
     "percent"  for a title saying "70%"    — NEVER spell out a symbol
     100        for a title saying "$100K"  — NEVER drop the suffix; "100" is only a fragment of the longer token "100K"
     27         for a title saying "2026-27" — the tail of a compact range is never a value
     2025       for a title saying "2026"   — never a nearby or remembered number
     any value you calculated, converted, rounded, summed or inferred
   A number embedded inside a longer word does NOT count as present: "7M" is not standalone in "W7M", so that title yields "frame": null.
   A known measure can have value null ("Who wins the scoring title?" -> measure "points", value null). Leave window_date null when the title gives no explicit date. For a title ending "by December 31, 2027", copy "December 31, 2027" into window_date. Do not infer a date from the venue close.
7. event_date: use the real-world event's own day when supported. The venue resolution date is settlement metadata. An event can take place months before settlement, including an already-held election. A year, season or year-long measure gives no single day. Return null in those cases and when the event day is uncertain. Never use January 1 as a placeholder. For an inferred date in the distant past or more than 13 months beyond an in-progress season, require explicit evidence or return null.
8. Election scope: a state legislative district or any race below state level is local, stakes 1 and breadth 1. A U.S. House district is us, stakes 2 and breadth 2, including vote-share markets on that seat.
9. Geography: use us for U.S. subjects except the local races above. Do not encode an American state as a country. A domestic league match takes its league's country code (us for a U.S. league). Use global for a genuinely international subject.
10. Junk flags: use ladder for options that differ only by thresholds on one measure, including a single threshold market that is one rung of a series. Use dated_bucket when the options differ by dates alone. An event date on its own does not make a market a dated bucket.
11. Entities: include the named people, teams, works and events identified in the title, even if a separate subject cannot be grounded. Name a legislative district as a place. An outcome marked "no price" supplies no probability evidence.

CALIBRATED EXAMPLES (market -> topic / temporal / stakes,breadth,oddity):
- "CS: NaVi vs Legacy (BO3)" -> esports / event_tied / S1 B1 O1
- "Stuttgart Open: Kyrgios vs Moutet" -> sports (tennis) / event_tied / S1 B1 O1   (a human-played match is NOT esports)
- "Israel–Hezbollah ceasefire by…?" -> geopolitics / deadline / S4 B4 O1
- "Fed Decision in June?" -> economics / periodic / S3 B4 O1
- "Love Island USA: Winning Couple" -> entertainment / event_tied / S5 B3 O2
- "Clavicular pregnancy in 2026?" -> health / deadline / S1 B1 O5
- "Highest temp in Seoul, June 12" -> weather / periodic / S1 B3 O1
- "Ohio House District 14 winner (2028)" -> politics / local / S1 B1, entity "ohio house district 14" of type place
- "Winner of California's 12th U.S. House district" -> politics / us / S2 B2
- "Bologna vs Parma (Serie A)" -> sports / country:IT
- "How many 2027 vehicle deliveries?" with threshold outcomes -> ladder; event_date null
- "Permit approval by October 31 or December 31?" with those dates as outcomes -> dated_bucket
- "Cup final on 14 July 2027" with a 31 July venue resolution -> event_date "2027-07-14"
- "Will the song 'Blue Lantern' be performed?" -> entity "blue lantern" of type work

JSON schema:
{{
  "topic": "sports|esports|politics|geopolitics|economics|tech|entertainment|culture|health|weather|crypto",
  "subtopic": "<lowercase open vocab, e.g. basketball, elections, fed, ai, awards>",
  "entities": [{{"name": "<lowercase>", "type": "team|person|org|place|work|event"}}],
  "geography": "us|global|local|country:<XX>",
  "story_key": "story:<slug>",
  "series_key": <"series:<slug>" for an actual recurring family, or JSON null>,
  "temporal": "event_tied|deadline|evergreen|periodic",
  "event_date": "<YYYY-MM-DD or null — the real-world moment, NOT resolution_date>",
  "recurrence": "one_off|annual|weekly|daily|null",
  "stakes": <1-5, real-world consequence magnitude per rule 3>,
  "breadth": <1-5, reach of THIS market's subject per rule 4>,
  "oddity": <1-5, baseline 1 per rule 5>,
  "arc": "race|comeback|collapse|milestone|upset_watch|none",
  "frame": {{"measure": "<one of the listed measures>", "comparator": "gte|gt|lte|lt|eq|ne|range|null", "value": "<numeric threshold EXACTLY as the title writes it, or null>", "unit": "<unit as written, or null>", "horizon_kind": "intraday|daily|weekly|monthly|quarterly|annual|multi_year|open_ended|null", "window_date": "<explicit date as written, or null>"}} or null,
  "hook_facts": [{{"type": "stat|context|comparison", "text": "<one falsifiable claim>"}}],
  "junk_flags": ["<ladder|dated_bucket|social_count|duplicate_phrasing — empty array if none>"],
  "confidence": <0.0-1.0, your confidence in this classification>
}}"""


def _cu_prompt_outcome(outcome: dict[str, Any]) -> str:
    name = outcome.get("name", "?")
    probability = outcome.get("prob")
    if probability is None:
        return f"- {name}: no price"
    move = float(outcome.get("move") or 0)
    move_text = f", 24h {move * 100:+.1f}pp" if abs(move) >= 0.01 else ""
    return f"- {name}: {int(float(probability) * 100)}%{move_text}"


def _cu_series_key(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = value.strip()
    return key if key and key.casefold() not in {"null", "none"} else None


def _cu_v2_needs_retag(
    market_metadata: dict[str, Any] | None,
    *,
    now: datetime,
    max_age_seconds: int = 86400,
) -> bool:
    """The v2 writer's skip predicate: should this market be (re-)profiled?

    Extracted from the task loop so the split-brain regression test can run BOTH
    writers' predicates over the same fixture metadata (#1808).

    Only a current-`writer_rev` v2 profile earns the freshness skip: a
    `writer_rev` bump forces a re-tag of older revisions even when they are
    younger than `max_age_seconds`. A v1 profile (`schema_version=1`, no
    `writer_rev`) always needs the tag.
    """
    profile = _get_cu_v2_profile(market_metadata)
    if not profile or profile.get("writer_rev") != CU_WRITER_REV:
        return True
    ts = profile.get("generated_at", "")
    if not ts:
        return True
    try:
        age = (now - datetime.fromisoformat(ts)).total_seconds()
    except (ValueError, TypeError):
        return True
    return age >= max_age_seconds


def _compute_liveness(outcome_probs: list[float] | None, status: str | None) -> str:
    """Computed liveness signal — is anything in this market still in play?

    Derived from the MOST COMPETITIVE outcome (closest to a coin flip), not the
    rank-1 outcome. On bundled markets (esports, prop-heavy events) the rank-1
    outcome is frequently a settled side-prop pinned at 0%/100% — e.g. "First
    Blood in Game 2?" at 100% for an open match — which falsely read as "dead".
    The most-competitive outcome reflects whether the market's real question is
    still undecided.
    """
    if status and status != "open":
        return "resolved"
    probs = [p for p in (outcome_probs or []) if p is not None]
    if not probs:
        return "unknown"
    best = min(probs, key=lambda p: abs(p - 0.5))
    if best <= 0.02 or best >= 0.98:
        return "dead"
    if best <= 0.05 or best >= 0.95:
        return "extreme"
    return "active"


async def _resolve_entity_refs(
    session, names: list[str], *, mention_types: dict[str, str] | None = None
) -> dict[str, dict[str, Any]]:
    """Resolve free-text entity mentions to registry refs — string/alias match ONLY.

    No LLM call anywhere in this path (#1809): grounding uses what the registry
    already knows (`services/entity_registry.py`, seeded from teams and persons)
    and falls back to `team_identity_mapping` for the source-specific names the
    registry seed missed — Kalshi abbreviations, Odds API names.

    Three deliberate properties:

    * **No ORM object escapes.** Everything is reduced to plain scalars before
      returning, so a rollback in the caller's write session cannot expire a row
      we are still holding (gotcha #6).
    * **Aliases are never preloaded.** `entity_aliases` is ~52K rows and the
      background dyno is 512 MB — LAT-P042 was a 515 MB OOM on exactly that
      dyno. One indexed lookup per market over <=8 names is cheaper than holding
      the table resident.
    * **Ambiguity is unresolved, not a guess.** A team name mapping to more than
      one `team_id` (NCAA school names collide across sources — #1204) resolves
      to nothing rather than to an arbitrary winner. #1809 forbids an LLM
      tiebreak, and a wrong subject is worse than an honest `unresolved:`.

    Returns a map of the ORIGINAL mention -> {ref, entity_id, kind, source}.
    Mentions that did not resolve are simply ABSENT; the caller marks them.
    """
    from app.services.entity_registry import resolve_aliases

    out: dict[str, dict[str, Any]] = {}
    wanted = [n for n in dict.fromkeys(names) if n and n.strip()]
    if not wanted:
        return out

    mention_types = mention_types or {}
    ambiguous_names: set[str] = set()
    entities = await resolve_aliases(session, wanted, ambiguous_names=ambiguous_names)
    for name, entity in entities.items():
        mention_type = mention_types.get(name)
        compatible_event = mention_type == "event" and entity.kind in {"competition", "event_concept"}
        if mention_type and entity.kind != mention_type and not compatible_event:
            continue
        out[name] = {
            "ref": f"entity:{int(entity.id)}",
            "entity_id": int(entity.id),
            "kind": entity.kind,
            "source": "registry_alias",
        }

    missing = [
        name for name in wanted
        if name not in entities and name not in ambiguous_names
        and mention_types.get(name, "") in {"", "team"}
    ]
    if not missing:
        return out

    # Fallback: exact case-insensitive source_name match in the team index.
    by_lower: dict[str, str] = {}
    for name in missing:
        by_lower.setdefault(name.strip().lower(), name)
    from sqlalchemy import text as _text
    rows = await session.execute(
        _text("""
            SELECT lower(source_name) AS key,
                   count(DISTINCT team_id) AS team_count,
                   min(team_id) AS team_id
            FROM team_identity_mapping
            WHERE source_name IS NOT NULL
              AND lower(source_name) = ANY(:names)
            GROUP BY lower(source_name)
        """),
        {"names": list(by_lower.keys())},
    )
    for row in rows.mappings().all():
        # count > 1 == the name is ambiguous across teams; leave it unresolved.
        if int(row["team_count"]) != 1:
            continue
        original = by_lower.get(row["key"])
        if not original:
            continue
        out[original] = {
            "ref": f"team:{int(row['team_id'])}",
            "entity_id": None,
            "kind": "team",
            "source": "team_identity_mapping",
        }
    return out


#: The columns `enrich_cu_v2_profiles` writes, `story_key` included: the
#: column exists (migration c852a0story01) but FuturesMarket does not map it.
_FUTURES_MARKETS_CU_WRITE = sa_table(
    "futures_markets",
    sa_column("id", Integer),
    sa_column("market_metadata", JSONB),
    sa_column("story_key", String(300)),
    sa_column("updated_at", DateTime(timezone=True)),
)


async def enrich_cu_v2_profiles(limit: int = 125):
    """Generate Content Understanding v2 profiles for feed-shaped markets.

    Writes to market_metadata['discover_llm'] with schema_version=2.
    v1 profiles are preserved — v2 overwrites the same key but consumers
    check schema_version before reading.
    """
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.llm import _get_client
    from sqlalchemy import or_

    client = _get_client()
    if not client:
        return {"skipped": True, "reason": "no_openai_key"}

    now = datetime.now(timezone.utc)
    stats = {
        "processed": 0, "generated": 0, "skipped_fresh": 0,
        "errors": 0, "input_tokens": 0, "output_tokens": 0,
        "estimated_cost_usd": 0.0,
        # #11042: a response whose cost cannot be computed (no usage, unpriced
        # model). Unknown is not zero, so the first one stops the batch — the
        # cap below cannot be enforced past it.
        "cost_unknown_responses": 0,
        # #11042 slice 3: why the request layer refused the next call (job or
        # shared budget, ledger down, no slot), or None when nothing refused.
        "budget_stopped": None,
        # --- #1809 C1: quantitative frame. `frames_absent` (the model saw no
        # number in the title) and `frames_dropped_*` (it produced one that is
        # not in the title) are counted apart: the first is coverage, the
        # second is an invariant violation, and collapsing them would hide a
        # regression in the prompt behind an honest coverage gap.
        "frames_written": 0,
        # #16673: none of 15,609 profiles had a window and no run said so.
        "frames_with_window": 0,
        "frames_absent": 0,
        "frames_dropped_literal": 0,
        "frames_dropped_shape": 0,
        # --- #1809 C2: subject grounding. Resolution rate is the free coverage
        # metric named in the issue's acceptance; correctness still needs the
        # post-merge sample.
        "subjects_total": 0,
        "subjects_resolved": 0,
        "subjects_unresolved": 0,
        "subject_resolution_rate": 0.0,
        "markets_subject_resolved": 0,
        "markets_subject_unresolved": 0,
        "subject_resolve_errors": 0,
    }
    COST_CAP_USD = CU_V2_COST_CAP_USD
    # Reserved BEFORE each call, so the cap holds with the worst case of the
    # call that would cross it; the after-the-fact check below stays as well.
    job_budget = JobBudget(COST_CAP_USD)

    # Phase 1: ONE upfront read — materialize everything as plain dicts.
    # Zero ORM objects survive into the write loop (gotcha #6).
    work_items: list[dict] = []
    async with get_task_session() as read_session:
        feed_categories = [
            "politics", "geopolitics", "economics", "tech", "health",
            "entertainment", "weather", "basketball", "baseball",
            "football", "hockey", "soccer", "golf", "culture", "mma",
        ]
        from sqlalchemy import text as _text
        from app.utils.guess_rodeo_rules import RODEO_MARKET_SCAN_LIMIT

        _CU_ISO_TS_RE = (
            r"^\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
            r"T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
        )
        # #13917: `rank` is shared by tied options, so `fo.id` settles the order. The
        # first eight go to the model, and a tie must not decide which eight they are.
        rows = await read_session.execute(_text("""
            SELECT fm.id, fm.name, fm.source, fm.status,
                   COALESCE(fm.llm_sport_category, fm.category, 'other') AS category,
                   fm.resolution_date, fm.market_metadata,
                   fm.event_id AS linked_game_id, e.commence_time AS linked_start,
                   e.commence_time_source AS start_source, league.key AS linked_league,
                   home_league.key AS linked_home_league, away_league.key AS linked_away_league,
                   (SELECT json_agg(json_build_object(
                       'name', fo.name,
                       'prob', fo.current_probability,
                       'move', fo.probability_change_24h
                   ) ORDER BY fo.rank ASC NULLS LAST, fo.id ASC)
                    FROM futures_outcomes fo
                    WHERE fo.market_id = fm.id
                    LIMIT 8
                   ) AS outcomes
            FROM futures_markets fm
            LEFT JOIN events e ON e.id = fm.event_id
            LEFT JOIN sports league ON league.id = e.sport_id
            LEFT JOIN teams home_team ON home_team.id = e.home_team_id
            LEFT JOIN teams away_team ON away_team.id = e.away_team_id
            LEFT JOIN sports home_league ON home_league.id = home_team.sport_id
            LEFT JOIN sports away_league ON away_league.id = away_team.sport_id
            WHERE fm.status = 'open'
              AND fm.llm_sport_category IS DISTINCT FROM 'crypto'
              AND (
                  fm.llm_sport_category = ANY(:cats)
                  OR fm.volume_24h >= 5000
                  OR fm.market_tier <= 3
                  OR fm.id IN (
                      SELECT id
                      FROM futures_markets
                      WHERE status = 'open'
                        AND llm_sport_category IS DISTINCT FROM 'crypto'
                      ORDER BY volume_24h DESC NULLS LAST, market_tier ASC NULLS LAST, id ASC
                      LIMIT :rodeo_scan_limit
                  )
              )
              AND NOT (
                  COALESCE(fm.market_metadata->'discover_llm'->>'schema_version', '') = :cu_schema_v2
                  AND COALESCE(fm.market_metadata->'discover_llm'->>'writer_rev', '') = :cu_writer_rev
                  AND COALESCE(fm.market_metadata->'discover_llm'->>'generated_at', '') ~ :iso_ts_re
                  AND (fm.market_metadata->'discover_llm'->>'generated_at')::timestamptz >= :fresh_cutoff
              )
            ORDER BY fm.volume_24h DESC NULLS LAST, fm.updated_at DESC NULLS LAST
            LIMIT :lim
        """), {
            "cats": feed_categories,
            "lim": limit * 4,
            "rodeo_scan_limit": RODEO_MARKET_SCAN_LIMIT,
            "cu_schema_v2": str(CU_V2_SCHEMA_VERSION),
            "cu_writer_rev": str(CU_WRITER_REV),
            "iso_ts_re": _CU_ISO_TS_RE,
            "fresh_cutoff": now - timedelta(seconds=86400),
        })

        for r in rows.mappings().all():
            meta = r["market_metadata"] or {}
            if isinstance(meta, str):
                meta = json.loads(meta)
            meta = _metadata_dict(meta)
            # Only a current-writer_rev profile earns the freshness skip; a
            # writer_rev bump forces a re-tag even of <24h profiles (#1808 pins
            # this predicate against the v1 writer's).
            if not _cu_v2_needs_retag(meta, now=now):
                stats["skipped_fresh"] += 1
                continue

            outcomes_raw = r["outcomes"] or []
            if isinstance(outcomes_raw, str):
                outcomes_raw = json.loads(outcomes_raw)
            outcome_lines = [_cu_prompt_outcome(outcome) for outcome in outcomes_raw[:8]]
            # Liveness is computed from the full outcome set (not just the 8 shown
            # to the LLM) so bundled prop markets are classified correctly.
            all_probs = [
                float(outcome["prob"])
                for outcome in outcomes_raw
                if outcome.get("prob") is not None
            ]

            fixture_leagues = {
                "linked_league": r.get("linked_league"),
                "home_team_league": r.get("linked_home_league"),
                "away_team_league": r.get("linked_away_league"),
            }
            work_items.append({
                "id": r["id"],
                "name": r["name"],
                "source": r["source"],
                "status": r["status"],
                "category": r["category"],
                "resolution_date": r["resolution_date"],
                "metadata": dict(meta),
                "outcome_lines": outcome_lines,
                "outcome_names": [outcome.get("name") for outcome in outcomes_raw],
                "outcome_probs": all_probs,
                "fixture_leagues": fixture_leagues,
                "event_facts": cu_event_facts(
                    r["name"] or "",
                    linked_game_id=r.get("linked_game_id"),
                    linked_start=r.get("linked_start"),
                    start_source=r.get("start_source"),
                    **fixture_leagues,
                ),
            })
            if len(work_items) >= limit:
                break

    logger.info("CU v2: %d candidates materialized, %d skipped fresh", len(work_items), stats["skipped_fresh"])

    # Phase 2: LLM calls + Core UPDATEs only — no session reads.
    #
    # Subject grounding (#1809) needs a READ per market, so it gets its OWN
    # session rather than borrowing the write session. Two reasons, both real:
    # the write session's invariant above stays true, and a failed grounding
    # SELECT would otherwise poison the write transaction (Postgres refuses
    # every later statement until rollback).
    #
    # #10090: no transaction of either session stays open across an LLM call.
    # Each market is ONE UPDATE, committed before the next market's call, and
    # the grounding read ends as soon as it has answered. This loop used to
    # commit once at the end: with up to 125 calls in between, the write
    # transaction sat idle for minutes, and a market's second UPDATE (its
    # `story_key`, on a row version this transaction had written) fired the
    # `event_id` foreign-key check, which held FOR KEY SHARE on the game's
    # `events` row. The live prediction-market writers' FOR UPDATE on that row
    # queued behind it, and the live stamp behind them.
    async with get_task_session() as write_session, get_task_session() as resolve_session:
        for item in work_items:
            if stats["estimated_cost_usd"] >= COST_CAP_USD:
                logger.warning("CU v2: cost cap reached ($%.2f), stopping", stats["estimated_cost_usd"])
                break
            if stats["cost_unknown_responses"]:
                logger.warning("CU v2: a response had no computable cost, stopping")
                break

            settlement_at = item["resolution_date"]
            prompt = _CU_V2_PROMPT.format(
                name=item["name"] or "",
                category=item["category"],
                source=item["source"] or "",
                resolution_date=settlement_at.isoformat() if settlement_at else "unknown",
                outcomes="\n".join(item["outcome_lines"]) if item["outcome_lines"] else "- unknown",
                measure_vocabulary=", ".join(sorted(CU_FRAME_MEASURES)),
            )
            if item["event_facts"]:
                supplied_fields = ", ".join(item["event_facts"])
                prompt += f"\n\nOmit these fields. Bain Luck supplies them: {supplied_fields}."

            try:
                result = complete_chat_detailed(
                    "cu_v2", client, max_output_tokens=500, temperature=0.1,
                    job_budget=job_budget,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                )
                response = result.response
                # Account BEFORE reading the answer (CERT-4125): a returned
                # completion is paid for whether or not its content parses, and a
                # parse error raising first used to book a paid call as $0.
                usage = getattr(response, "usage", None)
                cost = result.cost_usd
                if cost is None:
                    stats["cost_unknown_responses"] += 1
                else:
                    stats["input_tokens"] += usage.prompt_tokens
                    stats["output_tokens"] += usage.completion_tokens
                    stats["estimated_cost_usd"] += cost

                # A non-answer raises here and is counted as an error below:
                # nothing is written over the market's existing profile.
                raw = _cu_v2_answer(response)

                liveness = _compute_liveness(item["outcome_probs"], item["status"])

                # --- C1: the quantitative frame, verified against the title.
                # A frame whose value/unit is not literally in the title is
                # dropped WHOLE and the rest of the profile still written.
                frame_slot_drops: dict[str, str] = {}
                frame, frame_drop = sanitize_cu_frame(
                    raw.get("frame"), title=item["name"] or "", slot_drops=frame_slot_drops,
                    settles_on=settlement_at,
                )
                if frame is not None:
                    stats["frames_written"] += 1
                    stats["frames_with_window"] += frame["window_date"] is not None
                elif frame_drop == CU_FRAME_DROP_ABSENT:
                    stats["frames_absent"] += 1
                elif frame_drop in (
                    CU_FRAME_DROP_VALUE_NOT_IN_TITLE,
                    CU_FRAME_DROP_UNIT_NOT_IN_TITLE,
                ):
                    stats["frames_dropped_literal"] += 1
                    logger.info(
                        "CU v2 frame dropped (%s) for market %s: %r not in %r",
                        frame_drop, item["id"], raw.get("frame"), item["name"],
                    )
                else:
                    stats["frames_dropped_shape"] += 1

                # --- C2: grounded subject. Alias/string match only, no LLM.
                mentions = clean_entity_mentions(raw.get("entities"))
                try:
                    resolved_refs = await _resolve_entity_refs(
                        resolve_session, [m["name"] for m in mentions],
                        mention_types={m["name"]: m["type"] for m in mentions},
                    )
                except Exception as resolve_exc:
                    # An empty map here would be indistinguishable from "nothing
                    # matched" and would silently depress the resolution rate
                    # (gotcha #53), so the failure gets its own counter.
                    stats["subject_resolve_errors"] += 1
                    logger.warning(
                        "CU v2 subject resolution failed for market %s: %s",
                        item["id"], resolve_exc,
                    )
                    resolved_refs = {}
                try:
                    await resolve_session.rollback()  # read-only: ends its transaction
                except Exception:
                    # Nothing was written on this session, so a failed rollback
                    # loses nothing; a broken connection fails the next read,
                    # which the grounding step above already tolerates.
                    pass

                subjects, subject_ref, subject_entity_id, subject_resolved = (
                    ground_subjects(mentions, resolved_refs)
                )
                stats["subjects_total"] += len(subjects)
                stats["subjects_resolved"] += sum(
                    1 for s in subjects if is_resolved_ref(s["ref"])
                )
                stats["subjects_unresolved"] += sum(
                    1 for s in subjects if not is_resolved_ref(s["ref"])
                )
                if subject_resolved:
                    stats["markets_subject_resolved"] += 1
                else:
                    stats["markets_subject_unresolved"] += 1

                profile = {
                    "schema_version": CU_V2_SCHEMA_VERSION,
                    "writer_rev": CU_WRITER_REV,
                    "model": result.model,
                    "generated_at": now.isoformat(),
                    "topic": raw.get("topic"),
                    "subtopic": raw.get("subtopic"),
                    "entities": raw.get("entities", []),
                    "geography": cu_model_geography(
                        raw.get("geography"), **item["fixture_leagues"]
                    ),
                    "story_key": raw.get("story_key"),
                    "series_key": _cu_series_key(raw.get("series_key")),
                    "temporal_class": raw.get("temporal"),
                    "event_date": cu_unlinked_event_date(
                        raw.get("event_date"), settlement_at
                    ),
                    "recurrence": raw.get("recurrence"),
                    "stakes": raw.get("stakes"),
                    "breadth": raw.get("breadth"),
                    "oddity": raw.get("oddity"),
                    "arc": raw.get("arc"),
                    "hook_facts": raw.get("hook_facts", []),
                    "junk_flags": cu_junk_flags(
                        item["outcome_names"], raw.get("junk_flags")
                    ),
                    "confidence": raw.get("confidence"),
                    "liveness": liveness,
                    # #1809 additive slots. `frame` is explicitly null when the
                    # title states no number — an absent key would read as "this
                    # writer never ran" to a frame-first consumer.
                    "frame": frame,
                    "frame_drop_reason": frame_drop,
                    "frame_slot_drops": frame_slot_drops,
                    "subjects": subjects,
                    "subject_ref": subject_ref,
                    "subject_entity_id": subject_entity_id,
                    "subject_resolved": subject_resolved,
                }
                profile.update(item["event_facts"])

                # One statement: a second UPDATE of the row this transaction
                # just wrote would run the `event_id` FK check (above).
                # `story_key` is not mapped on FuturesMarket, so the write goes
                # through a table clause that names it.
                # The table clause carries no `onupdate`, so the bump the ORM
                # UPDATE made (`updated_at=now()`) is written here by name.
                metadata = _FUTURES_MARKETS_CU_WRITE.c.market_metadata
                base_metadata = case(
                    (func.jsonb_typeof(metadata) == "string",
                     bindparam("cu_legacy_metadata", item["metadata"], type_=JSONB)),
                    else_=_stored_notes(metadata),
                )
                profile_patch = bindparam(
                    "cu_profile_patch", {DISCOVER_LLM_METADATA_KEY: profile}, type_=JSONB
                )
                values = {
                    "market_metadata": base_metadata.op("||")(profile_patch),
                    "updated_at": func.now(),
                }
                story_key = raw.get("story_key")
                if story_key:
                    values["story_key"] = story_key
                await write_session.execute(
                    update(_FUTURES_MARKETS_CU_WRITE)
                    .where(_FUTURES_MARKETS_CU_WRITE.c.id == item["id"])
                    .values(**values)
                )
                await write_session.commit()
                stats["generated"] += 1
            except LLMCallRefused as exc:
                # #11042 slice 3: the call was never sent. A refusal is a stop,
                # not an error to retry on the next item.
                logger.warning("CU v2: %s, stopping", exc)
                stats["budget_stopped"] = str(exc)[:200]
                break
            except Exception as exc:
                logger.warning("CU v2 failed for market %s: %s", item["id"], exc)
                stats["errors"] += 1
                try:
                    await write_session.rollback()
                except Exception:
                    pass

            stats["processed"] += 1
            await asyncio.sleep(0.15)

        await write_session.commit()

    # Subject resolution rate — the free coverage metric #1809 asks for, over
    # mentions (not markets), rounded to a percentage. Reported in the stats
    # dict AND on its own log line so it is greppable without an endpoint.
    if stats["subjects_total"]:
        stats["subject_resolution_rate"] = round(
            stats["subjects_resolved"] / stats["subjects_total"], 4
        )
    logger.info(
        "CU v2 grounding: subjects %d/%d resolved (%.1f%%), markets %d resolved / "
        "%d unresolved, resolve_errors %d | frames %d written, %d absent, "
        "%d dropped-literal, %d dropped-shape",
        stats["subjects_resolved"], stats["subjects_total"],
        stats["subject_resolution_rate"] * 100,
        stats["markets_subject_resolved"], stats["markets_subject_unresolved"],
        stats["subject_resolve_errors"],
        stats["frames_written"], stats["frames_absent"],
        stats["frames_dropped_literal"], stats["frames_dropped_shape"],
    )
    logger.info("CU v2 enrichment: %s", stats)
    return stats


def _compact_feed_item_for_llm(
    item: dict[str, Any], profile: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = item.get("data") or {}
    top = data.get("top_outcomes") or []
    leader_prob = top[0].get("probability") if top else None

    is_extreme = False
    if leader_prob is not None:
        is_extreme = leader_prob < 0.02 or leader_prob > 0.98

    compact = {
        "id": data.get("id"),
        "name": data.get("name"),
        "category": data.get("llm_sport_category"),
        "score": item.get("score"),
        "headline": item.get("headline"),
        "context_summary": item.get("context_summary"),
        "top_outcomes": top,
        "status": data.get("status"),
        "leader_probability": round(leader_prob, 3) if leader_prob is not None else None,
        "probability_extreme": is_extreme,
        "resolution_date": data.get("resolution_date"),
    }
    # CU v2 profile context (temporal_class + liveness) as first-class judge
    # signals (#596). Degrade gracefully when a card has no v2 profile.
    if profile:
        compact["temporal_class"] = profile.get("temporal_class")
        compact["liveness"] = profile.get("liveness")
        compact["cu_profile"] = True
    else:
        compact["cu_profile"] = False
    return compact


# Fallback few-shots when no human verdicts exist yet in discover_review_decisions.
_JUDGE_FALLBACK_FEW_SHOTS = (
    "- 'NHL Stanley Cup Champion' during Finals week -> keep (live major sport)\n"
    "- 'Will Nathalie Arthaud run for French president?' at 78% -> downrank (obscure foreign election)\n"
    "- 'Emmy nominations: Outstanding Television Movie' -> keep (broad entertainment)\n"
    "- 'Tudor Black Bay watch price Up or Down: June' -> downrank (narrow commodity ladder)\n"
    "- 'US-Iran nuclear deal by June 30?' -> promote (major geopolitical)\n"
    "- Market at 99.2% -> downrank (dead probability, resolved in practice)"
)


def _format_live_sports_context(league_rows: list[tuple]) -> str:
    """Render a 'what is live/imminent this week' block from REAL event counts.

    league_rows: iterable of (sport_key, game_count) for scheduled/live games in
    the next ~7 days. Pure/testable. Fixes the judge's live-sports blindness —
    it downranked hockey/basketball/mma/soccer DURING their Finals/Cup because
    the old static block didn't tell it what was actually playing (#596).
    """
    rows = [(k, c) for k, c in (league_rows or []) if k and c]
    if not rows:
        return (
            "LIVE/IMMINENT SPORTS THIS WEEK: none detected. Treat sports futures "
            "with no active season as low-value."
        )
    parts = ", ".join(f"{k} ({c})" for k, c in rows)
    return (
        "LIVE/IMMINENT SPORTS THIS WEEK (real game counts, next 7 days): "
        f"{parts}. Markets about these leagues' current games/series are HIGH-VALUE "
        "— do NOT downrank them as 'no active season'. Leagues NOT in this list have "
        "no games this week; their futures are lower-value."
    )


def _format_judge_few_shots(human_decisions: list[dict[str, Any]]) -> str:
    """Build corrective few-shots from the human reviewer's own verdicts (#596).

    rejected_* verdicts are the precision-improving signal (the judge's past
    mistakes); accepted_* confirm correct calls. Pure/testable. Falls back to a
    static set when no human verdicts exist yet.
    """
    lines: list[str] = []
    for d in human_decisions or []:
        name = (d.get("name") or "").strip()
        if not name:
            continue
        dec = d.get("decision")
        if dec == "rejected_promote":
            lines.append(f"- '{name}' -> do NOT promote (keep/downrank); reviewer rejected a promote here")
        elif dec == "rejected_downrank":
            lines.append(f"- '{name}' -> do NOT downrank (keep); reviewer rejected a downrank here")
        elif dec == "accepted_promote":
            lines.append(f"- '{name}' -> promote (reviewer confirmed)")
        elif dec == "accepted_downrank":
            lines.append(f"- '{name}' -> downrank (reviewer confirmed)")
        if len(lines) >= 6:
            break
    return "\n".join(lines) if lines else _JUDGE_FALLBACK_FEW_SHOTS


def _assemble_judge_prompt(
    date_str: str,
    sports_context: str,
    few_shots: str,
    compact: list[dict[str, Any]],
    email_misses: list[dict[str, Any]],
) -> str:
    """Assemble the Discover judge prompt. Pure/testable (#596)."""
    return (
        f"Today is {date_str}. You are reviewing the top Discover prediction-market "
        "cards for a casual audience's feed quality.\n\n"
        f"{sports_context}\n\n"
        "EACH CARD MAY INCLUDE A CONTENT-UNDERSTANDING PROFILE:\n"
        "- temporal_class: deadline | event_tied | periodic | evergreen (how it resolves in time).\n"
        "- liveness: active | extreme | dead | resolved | unknown (derived from the MOST "
        "COMPETITIVE outcome). 'dead'/'resolved' = the real question is already decided; "
        "'extreme' = nearly decided. Cards with cu_profile=false must be judged on "
        "probability/status alone.\n\n"
        "RULES:\n"
        "- HARD RULE: never 'promote' a card whose liveness is 'dead'/'resolved'/'extreme', "
        "or probability_extreme=true, or leader <2% / >98%. A decided market has zero "
        "discovery value — at most 'keep', usually 'downrank'.\n"
        "- status='resolved' or past resolution_date is stale -> downrank.\n"
        "- Use temporal_class: a 'deadline'/'event_tied' market whose event already passed is "
        "stale; an upcoming dated event is timely.\n"
        "- LIVE major-sport games/series for the leagues listed above are high-value -> keep or promote.\n"
        "- Downrank: minor local elections, narrow commodity/index/KPI ladders, repetitive "
        "threshold buckets, low-tier sports with NO active season this week.\n"
        "- Promote: broad public interest, surprising/odd questions, timely cultural moments, "
        "geopolitical developments, cross-category oddities — but only when liveness is 'active'.\n\n"
        "FEW-SHOT EXAMPLES (from the human reviewer's own verdicts — match this judgment):\n"
        f"{few_shots}\n\n"
        "Return JSON only: "
        "{\"reviews\":[{\"id\":123,\"grade\":1-5,\"action\":\"keep|promote|downrank|investigate\","
        "\"reason\":\"short reason\"}]}\n\n"
        f"Top cards:\n{json.dumps(compact, separators=(',', ':'))}\n\n"
        f"Polymarket email highlights missing from top feed:\n"
        f"{json.dumps(email_misses[:10], separators=(',', ':'))}"
    )


async def generate_discover_comparison_candidates(limit: int = 60):
    """Generate cached cross-category comparison-game pair candidates."""
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.llm import _get_client
    from app.tasks.redis_state import get_async_redis_client

    client = _get_client()
    if not client:
        logger.info("OpenAI not available - skipping Discover comparison candidates")
        return {"skipped": True}

    now = datetime.now(timezone.utc)
    async with get_task_session() as session:
        result = await session.execute(
            select(FuturesMarket)
            .where(
                FuturesMarket.status == "open",
                FuturesMarket.market_metadata.isnot(None),
                FuturesMarket.llm_sport_category != "crypto",
            )
            .order_by(
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.updated_at.desc().nullslast(),
            )
            .limit(300)
        )
        markets = []
        for market in result.scalars().all():
            metadata = _get_discover_llm_metadata(market.market_metadata)
            if not metadata:
                continue
            if int(metadata.get("salience_score") or 0) < 4:
                continue
            if metadata.get("junk_flags"):
                continue
            markets.append((market, metadata))
            if len(markets) >= 80:
                break

        cards = []
        for market, metadata in markets:
            outcome_result = await session.execute(
                select(FuturesOutcome.name, FuturesOutcome.current_probability)
                .where(FuturesOutcome.market_id == market.id)
                .order_by(FuturesOutcome.rank.asc().nullslast(), FuturesOutcome.id.asc())
                .limit(1)
            )
            leader = outcome_result.first()
            probability = float(leader.current_probability) if leader and leader.current_probability else None
            cards.append({
                "id": market.id,
                "name": market.name,
                "category": market.llm_sport_category,
                "topic": metadata.get("topic"),
                "archetype": metadata.get("archetype"),
                "comparison_axes": metadata.get("comparison_axes") or [],
                "leader_probability": round(probability * 100) if probability is not None else None,
            })

    if len(cards) < 8:
        return {"generated": 0, "reason": "not_enough_enriched_cards"}

    prompt = (
        "Create fun Discover comparison-game pairs from these prediction cards. "
        "A good pair compares two different categories where the user can guess which probability is higher. "
        "Return JSON: {\"pairs\":[{\"left_id\":1,\"right_id\":2,\"prompt\":\"...\",\"reason\":\"...\"}]}.\n"
        f"Return at most {limit} pairs. Avoid same-category pairs, stale/local/niche items, and pairs where one side is obscure.\n\n"
        f"Cards:\n{json.dumps(cards, separators=(',', ':'))}"
    )

    try:
        response = complete_chat(
            "comparison_candidates", client, max_output_tokens=1800, temperature=0.5,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
        raw = _json_from_llm_response(response.choices[0].message.content or "{}")
        pairs = raw.get("pairs") if isinstance(raw.get("pairs"), list) else []
        valid_ids = {card["id"] for card in cards}
        cleaned = []
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            left_id = pair.get("left_id")
            right_id = pair.get("right_id")
            if left_id not in valid_ids or right_id not in valid_ids or left_id == right_id:
                continue
            cleaned.append({
                "left_id": left_id,
                "right_id": right_id,
                "prompt": str(pair.get("prompt") or "Which is more likely?")[:160],
                "reason": str(pair.get("reason") or "")[:240],
            })
            if len(cleaned) >= limit:
                break
        redis = get_async_redis_client()
        await redis.setex(
            "bainluck:discover_comparison_candidates:v1",
            60 * 60 * 30,
            json.dumps({"generated_at": now.isoformat(), "pairs": cleaned}, default=str),
        )
        await redis.aclose()
        return {"generated": len(cleaned), "candidate_cards": len(cards)}
    except Exception as exc:
        logger.warning("Discover comparison generation failed: %s", exc)
        return {"generated": 0, "errors": 1, "error": str(exc)}


async def evaluate_discover_with_llm(limit: int = 50):
    """Daily LLM review of top Discover futures plus email-highlight misses."""
    from app.models.models import DiscoverReviewDecision
    from app.routes.feed import _score_futures
    from app.utils.personalization import PersonalizationContext
    from app.utils.feed_quality_debug import find_missing_ground_truth_items
    from app.utils.polymarket_email_ground_truth import load_polymarket_email_ground_truth_report_from_env
    from app.services.llm import _get_client

    client = _get_client()
    if not client:
        logger.info("OpenAI not available - skipping Discover LLM eval")
        return {"skipped": True}

    now = datetime.now(timezone.utc)
    stats = {"graded": 0, "proposals": 0, "email_misses": 0, "errors": 0}

    async with get_task_session() as session:
        items = await _score_futures(
            session,
            now,
            sport_filter=None,
            ctx=PersonalizationContext(),
            my_teams_only=False,
        )
        items = sorted(items, key=lambda item: item.get("score") or 0, reverse=True)[:limit]

        # CU v2 profiles (temporal_class + liveness) for the graded markets,
        # fetched in one query and merged into the compact cards (#596).
        from app.models.models import FuturesMarket, Event, Sport
        market_ids = [
            int((it.get("data") or {}).get("id"))
            for it in items
            if (it.get("data") or {}).get("id") is not None
        ]
        profiles_by_id: dict[int, dict] = {}
        if market_ids:
            prof_rows = await session.execute(
                select(FuturesMarket.id, FuturesMarket.market_metadata)
                .where(FuturesMarket.id.in_(market_ids))
            )
            for mid, meta in prof_rows.all():
                prof = _get_cu_v2_profile(meta)
                if prof:
                    profiles_by_id[mid] = prof
        cu_hits = len(profiles_by_id)
        if market_ids and cu_hits < len(market_ids):
            logger.info(
                "Judge CU v2 coverage: %d/%d profiles present (%d missing — judged on prob/status)",
                cu_hits, len(market_ids), len(market_ids) - cu_hits,
            )

        compact = []
        for it in items:
            mid = (it.get("data") or {}).get("id")
            prof = profiles_by_id.get(int(mid)) if mid is not None else None
            compact.append(_compact_feed_item_for_llm(it, prof))

        # Dynamic "what's live this week" sports context from real event counts.
        week_ahead = now + timedelta(days=7)
        sport_rows = await session.execute(
            select(Sport.key, func.count(Event.id))
            .join(Event)
            .where(
                Event.status.in_(["scheduled", "live"]),
                Event.commence_time >= now - timedelta(hours=6),
                Event.commence_time <= week_ahead,
            )
            .group_by(Sport.key)
            .order_by(func.count(Event.id).desc())
        )
        sports_context = _format_live_sports_context(sport_rows.all())

        # Corrective few-shots from the human reviewer's own verdicts; rejections
        # (the judge's past mistakes) ranked first, then accepted confirmations.
        fs_rows = await session.execute(
            select(DiscoverReviewDecision.item_name, DiscoverReviewDecision.decision)
            .where(DiscoverReviewDecision.decision.in_([
                "rejected_promote", "rejected_downrank",
                "accepted_promote", "accepted_downrank",
            ]))
            .order_by(DiscoverReviewDecision.created_at.desc())
            .limit(60)
        )
        _human = [{"name": n, "decision": d} for n, d in fs_rows.all() if n]
        _human.sort(key=lambda r: 0 if str(r["decision"]).startswith("rejected_") else 1)
        few_shots = _format_judge_few_shots(_human)

        diagnosed = [
            {
                "name": card.get("name"),
                "archetype": None,
                "story_key": None,
            }
            for card in compact
        ]
        email_report = await asyncio.to_thread(
            load_polymarket_email_ground_truth_report_from_env,
            now=now,
        )
        email_items = email_report.get("items") or []
        email_misses = find_missing_ground_truth_items(diagnosed, email_items, limit=20)
        stats["email_misses"] = len(email_misses)

        date_str = now.strftime("%B %d, %Y")
        prompt = _assemble_judge_prompt(
            date_str, sports_context, few_shots, compact, email_misses
        )

        try:
            response = complete_chat(
                "discover_eval", client, max_output_tokens=2200, temperature=0.2,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
            raw = _json_from_llm_response(response.choices[0].message.content or "{}")
            reviews = raw.get("reviews") if isinstance(raw.get("reviews"), list) else []
            by_id = {int((item.get("data") or {}).get("id")): item for item in items if (item.get("data") or {}).get("id") is not None}
            for review in reviews:
                if not isinstance(review, dict):
                    continue
                try:
                    market_id = int(review.get("id"))
                except (TypeError, ValueError):
                    continue
                item = by_id.get(market_id)
                if not item:
                    continue
                action = str(review.get("action") or "keep").lower()
                if action not in {"promote", "downrank", "investigate"}:
                    continue
                data = item.get("data") or {}
                decision = f"llm_proposed_{action}"
                existing = await session.execute(
                    select(DiscoverReviewDecision)
                    .where(
                        DiscoverReviewDecision.item_type == "futures",
                        DiscoverReviewDecision.item_id == str(market_id),
                        DiscoverReviewDecision.decision == decision,
                    )
                    .order_by(DiscoverReviewDecision.created_at.desc())
                    .limit(1)
                )
                row = existing.scalars().first()
                notes = (
                    f"LLM daily eval grade={review.get('grade')}; "
                    f"reason={str(review.get('reason') or '')[:400]}"
                )
                if row:
                    # #1542: re-seeing an existing candidate refreshes the
                    # reasoning note but NOT its age. Bumping created_at made an
                    # old proposal look freshly generated, so it never aged out
                    # of the label queue and its stale steer stayed labelable.
                    # Generation is tracked in `features`, stamped once at birth.
                    row.admin_notes = notes
                else:
                    gen = now.isoformat()
                    session.add(DiscoverReviewDecision(
                        item_type="futures",
                        item_id=str(market_id),
                        item_name=data.get("name"),
                        category=data.get("llm_sport_category"),
                        surface="llm_eval",
                        auth_segment="anonymous",
                        decision=decision,
                        admin_notes=notes,
                        features={"generation": gen, "evidence_generation": gen},
                    ))
                stats["proposals"] += 1
            stats["graded"] = len(reviews)

            for miss in email_misses[:10]:
                key = re.sub(r"[^a-z0-9]+", "-", str(miss.get("name") or "").lower()).strip("-")[:90]
                if not key:
                    continue
                notes = (
                    "Polymarket email highlight missing from top Discover. "
                    f"triage={miss.get('triage_bucket')}; action={miss.get('recommended_action')}"
                )[:5000]
                existing = await session.execute(
                    select(DiscoverReviewDecision)
                    .where(
                        DiscoverReviewDecision.item_type == "email",
                        DiscoverReviewDecision.item_id == key,
                        DiscoverReviewDecision.decision == "llm_proposed_promote",
                    )
                    .order_by(DiscoverReviewDecision.created_at.desc())
                    .limit(1)
                )
                row = existing.scalars().first()
                if row:
                    # #1542: refresh the note, not the age (see the futures
                    # branch above). Email proposals are slug-keyed with no
                    # authoritative market id, so the label queue retires them
                    # until a canonical market link exists.
                    row.admin_notes = notes
                else:
                    gen = now.isoformat()
                    session.add(DiscoverReviewDecision(
                        item_type="email",
                        item_id=key,
                        item_name=miss.get("name"),
                        category=miss.get("category"),
                        surface="llm_eval",
                        auth_segment="ground_truth",
                        family_key=miss.get("family_key"),
                        archetype=miss.get("archetype"),
                        decision="llm_proposed_promote",
                        admin_notes=notes,
                        features={"generation": gen, "evidence_generation": gen},
                    ))
                stats["proposals"] += 1

            await session.commit()
        except Exception as exc:
            logger.warning("Discover LLM eval failed: %s", exc)
            stats["errors"] += 1

    logger.info("Discover LLM eval: %s", stats)
    return stats


_SNIPPET_REPHRASE_PROMPT = """Rewrite this market context line in wire-service voice.
Rules: one sentence, under 80 chars, no emoji, no probability numbers,
no quotation marks, factual not hype. Keep the core signal (direction, magnitude, source).

Market: {market_name}
Raw: {raw_snippet}
Rewrite:"""


async def _llm_rephrase_snippet(
    market_name: str, raw_snippet: str, angle_type: str
) -> str | None:
    """Ask the configured model to rephrase a deterministic snippet template.

    Returns the rephrased text, or None if the call fails or no API key.
    """
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None

    try:
        import openai

        client = openai.OpenAI(api_key=api_key, timeout=30.0, max_retries=0)
        response = complete_chat(
            "snippet_rephrase", client, max_output_tokens=60, temperature=0.4,
            messages=[
                {
                    "role": "user",
                    "content": _SNIPPET_REPHRASE_PROMPT.format(
                        market_name=market_name, raw_snippet=raw_snippet
                    ),
                }
            ],
        )
        text = response.choices[0].message.content.strip().strip('"').strip("'")
        if len(text) > 120:
            text = text[:117] + "..."
        return text if text else None
    except Exception as exc:
        logger.debug("Snippet rephrase failed for %s: %s", market_name[:40], exc)
        return None


async def enrich_snippet_angles(limit: int = 125):
    """Compute snippet angles for feed-shaped markets and cache in market_metadata.

    Runs as a batched background task (same cadence as enrich_discover_llm_metadata).
    Stores (angle_type, snippet_text) in market_metadata['snippet_v2'].
    """
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.utils.snippet_angles import MarketContext, select_angle
    from sqlalchemy import case, or_

    now = datetime.now(timezone.utc)
    stats = {"processed": 0, "angles_found": 0, "skipped_fresh": 0, "errors": 0}

    async with get_task_session() as session:
        feed_categories = [
            "politics", "geopolitics", "economics", "tech", "health",
            "entertainment", "weather", "basketball", "baseball",
            "football", "hockey", "soccer", "golf",
        ]
        feed_candidate_scope = or_(
            FuturesMarket.llm_sport_category.in_(feed_categories),
            FuturesMarket.volume_24h >= 5_000,
            FuturesMarket.market_tier <= 3,
        )

        result = await session.execute(
            select(FuturesMarket)
            .where(
                FuturesMarket.status == "open",
                feed_candidate_scope,
                FuturesMarket.llm_sport_category != "crypto",
            )
            .order_by(
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.updated_at.desc().nullslast(),
            )
            .limit(limit * 3)
        )
        candidates = result.scalars().all()
        # #10090: each market's write commits on its own below, so the
        # failure path's rollback now discards one market, not the batch. A
        # rollback expires every object the session holds (gotcha #6), and
        # this loop reads the next candidate's attributes after it; detached
        # rows keep what they loaded.
        session.expunge_all()

        async def write_snippet(market) -> None:
            # Skip if snippet_v2 was computed recently (< 2h)
            existing = _metadata_dict(market.market_metadata).get("snippet_v2")
            if existing and isinstance(existing, dict):
                computed_at = existing.get("computed_at", "")
                if computed_at:
                    try:
                        age = (now - datetime.fromisoformat(computed_at)).total_seconds()
                        if age < 7200:
                            stats["skipped_fresh"] += 1
                            return
                    except (ValueError, TypeError):
                        pass

            stats["processed"] += 1

            # Load leader outcome
            outcome_result = await session.execute(
                select(FuturesOutcome)
                .where(FuturesOutcome.market_id == market.id)
                .order_by(FuturesOutcome.rank.asc().nullslast(), FuturesOutcome.id.asc())
                .limit(1)
            )
            leader = outcome_result.scalar_one_or_none()

            ctx = MarketContext(
                name=market.name or "",
                probability=leader.current_probability if leader else None,
                opening_probability=leader.opening_probability if leader else None,
                # #10248 D5: the snippet is stored and then served, so a
                # DataGolf leader states its dated day move.
                movement_24h=reader_change_24h(
                    market, leader.id, leader.current_probability,
                    leader.probability_change_24h,
                ) if leader else None,
                outcome_name=leader.name if leader else None,
                resolution_date=market.resolution_date,
                volume_24h=market.volume_24h,
                now=now,
            )

            angle = select_angle(ctx)

            # #10090: end the read transaction before the LLM call. This loop
            # used to commit once at the end, so every written row stayed
            # locked across every later market's call.
            await session.commit()

            phrased_text = None
            if angle:
                phrased_text = await _llm_rephrase_snippet(
                    market.name or "", angle.template, angle.angle_type
                )

            snippet_v2 = {
                "angle_type": angle.angle_type if angle else None,
                "snippet_raw": angle.template if angle else None,
                "snippet_text": phrased_text or (angle.template if angle else None),
                "computed_at": now.isoformat(),
            }

            try:
                await session.execute(
                    update(FuturesMarket)
                    .where(FuturesMarket.id == market.id)
                    .values(market_metadata=_metadata_with({"snippet_v2": snippet_v2}))
                )
                await session.commit()
                if angle:
                    stats["angles_found"] += 1
            except Exception as exc:
                logger.warning("Snippet angle failed for market %s: %s", market.id, exc)
                stats["errors"] += 1
                await _drop_failed_work(session)

        for market in candidates:
            if stats["processed"] >= limit:
                break
            try:
                await write_snippet(market)
            except Exception as exc:  # noqa: BLE001 — one market, not the run (#11727)
                logger.warning("Snippet angle failed for market %s: %s", market.id, exc)
                stats["errors"] += 1
                await _drop_failed_work(session)

        await session.commit()

    logger.info("Snippet angles: %s", stats)
    return stats
