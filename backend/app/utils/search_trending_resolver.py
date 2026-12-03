"""Strict held-entity resolution for public Search Trending chips (#14324).

`GET /api/events/search/trending` previously published raw lowercased user
strings from Redis (`"los angeles fc`"`, `"lafc"`), exposing typing typos,
punctuation noise, duplicate aliases, and arbitrary unresolved strings.

This module resolves collapsed trending candidates strictly against held
indexed entity stores (no `futures_markets` or `futures_outcomes` scans):
1. Leagues (`Sport` rows, league/tournament search aliases, `competition` entities)
2. Teams (`Entity(kind="team")` aliases + indexed `Team` lookups via `teams_pkey`,
   `ix_teams_name_trgm`, and `ix_teams_alt_names`)
3. People & event concepts (`Entity(kind="person"|"event_concept")` via
   `ix_entity_aliases_alias_norm`)

Any candidate that does not resolve cleanly to one of those is dropped.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.major_team_search import MAJOR_TEAM_QUERY_ALIASES
from app.config.team_aliases import CLUB_QUERY_SHORT_FORMS, CURATED_TEAM_ALIASES
from app.models.models import Entity, EntityAlias, Sport, Team
from app.utils.search_trending import (
    ResolvedTrendingEntity,
    merge_resolved_trending,
    normalize_trending_lookup_key,
    sanitize_trending_candidate,
)

# Marquee leagues used to pick the canonical club when an alias/mascot is shared
# across divisions or leagues (matches `events._MARQUEE_TEAM_SPORT_KEYS` order).
_MARQUEE_SPORT_ORDER: tuple[str, ...] = (
    "americanfootball_nfl",
    "basketball_nba",
    "baseball_mlb",
    "icehockey_nhl",
    "soccer_usa_mls",
    "soccer_epl",
    "soccer_uefa_champs_league",
    "basketball_wnba",
    "mma_ufc",
)
_MARQUEE_SPORT_SET: frozenset[str] = frozenset(_MARQUEE_SPORT_ORDER)
_MARQUEE_SPORT_RANK: dict[str, int] = {
    key: idx for idx, key in enumerate(_MARQUEE_SPORT_ORDER)
}

_CLUB_SUFFIX_TOKENS: frozenset[str] = frozenset({"fc", "sc", "cf", "afc"})
_AMBIGUOUS_MASCOT_SKIP_TOKENS: frozenset[str] = frozenset(
    {
        "fc",
        "sc",
        "cf",
        "afc",
        "united",
        "city",
        "town",
        "state",
        "tech",
        "athletic",
        "rovers",
        "wanderers",
        "county",
        "sporting",
    }
)
_SPORTS_UPPER_TOKENS: frozenset[str] = frozenset(
    {"fc", "sc", "cf", "afc", "dc", "la", "ny", "kc", "lafc", "nyc", "stl"}
)
_PHRASE_DISPLAY_NAMES: dict[tuple[str, ...], str] = {
    ("us", "open"): "US Open",
    ("french", "open"): "French Open",
    ("australian", "open"): "Australian Open",
    ("aus", "open"): "Australian Open",
    ("indian", "wells"): "Indian Wells",
    ("miami", "open"): "Miami Open",
    ("madrid", "open"): "Madrid Open",
    ("italian", "open"): "Italian Open",
    ("canadian", "open"): "Canadian Open",
    ("cincinnati", "open"): "Cincinnati Open",
    ("monte", "carlo"): "Monte Carlo Masters",
    ("pga", "championship"): "PGA Championship",
}


def _build_team_alias_reverse_index() -> tuple[
    dict[str, set[str]],
    dict[tuple[str, str], set[str]],
]:
    alias_to_team_names: dict[str, set[str]] = defaultdict(set)
    per_team_aliases: dict[tuple[str, str], set[str]] = defaultdict(set)

    for (sport_key, team_name), aliases in CURATED_TEAM_ALIASES.items():
        for alias in aliases:
            norm = normalize_trending_lookup_key(alias)
            if norm:
                alias_to_team_names[norm].add(team_name)
                per_team_aliases[(sport_key, team_name)].add(norm)

    for (sport_key, team_name), aliases in MAJOR_TEAM_QUERY_ALIASES.items():
        for alias in aliases:
            norm = normalize_trending_lookup_key(alias)
            if norm:
                alias_to_team_names[norm].add(team_name)
                per_team_aliases[(sport_key, team_name)].add(norm)

    for tokens, club_name in CLUB_QUERY_SHORT_FORMS.items():
        norm = normalize_trending_lookup_key(" ".join(tokens))
        if norm:
            alias_to_team_names[norm].add(club_name)

    return dict(alias_to_team_names), dict(per_team_aliases)


_ALIAS_TO_TEAM_NAMES, _CURATED_AND_MAJOR_ALIASES_BY_TEAM = (
    _build_team_alias_reverse_index()
)
_SHORT_FORM_TO_CANONICAL_LOWER: dict[str, str] = {
    normalize_trending_lookup_key(" ".join(tokens)): club_name.lower()
    for tokens, club_name in CLUB_QUERY_SHORT_FORMS.items()
}


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _strip_club_suffix(norm_name: str) -> str:
    tokens = norm_name.split()
    while len(tokens) >= 2 and tokens[-1] in _CLUB_SUFFIX_TOKENS:
        tokens = tokens[:-1]
    return " ".join(tokens)


def _smart_alt_name_variants(sanitized: str, norm: str) -> list[str]:
    """Build plausible exact JSONB alternate_names strings for jsonb_path_ops `@>`."""
    variants: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        if val and val not in seen:
            seen.add(val)
            variants.append(val)

    _add(sanitized)
    _add(sanitized.title())
    words = norm.split()
    if words:
        sports_titled = " ".join(
            w.upper() if w in _SPORTS_UPPER_TOKENS else w.capitalize() for w in words
        )
        _add(sports_titled)
        if len(words) == 1:
            _add(words[0].upper())
    return variants


def _is_postgresql(db: Any) -> bool:
    bind = None
    if hasattr(db, "get_bind"):
        try:
            bind = db.get_bind()
        except Exception:
            bind = None
    if bind is None:
        bind = getattr(db, "bind", None)
    if bind is None:
        sync_sess = getattr(db, "sync_session", None)
        bind = getattr(sync_sess, "bind", None)
    dialect = getattr(bind, "dialect", None)
    return getattr(dialect, "name", "") == "postgresql"


def _load_sport_alias_maps() -> tuple[
    dict[str, list[str]],
    dict[tuple[str, ...], list[str]],
]:
    from app.routes.events import _SPORT_SEARCH_ALIASES, _SPORT_SEARCH_PHRASE_ALIASES

    return _SPORT_SEARCH_ALIASES, _SPORT_SEARCH_PHRASE_ALIASES


async def _query_entities_by_kind(
    db: AsyncSession,
    kind: str,
    norms: set[str],
) -> dict[str, Entity]:
    """Resolve normalized mentions strictly via indexed `entity_aliases.alias_norm`."""
    if not norms:
        return {}

    best: dict[str, tuple[float, float, int, Entity]] = {}
    alias_stmt = (
        select(EntityAlias.alias_norm, EntityAlias.confidence, Entity)
        .join(EntityAlias, EntityAlias.entity_id == Entity.id)
        .where(
            Entity.kind == kind,
            EntityAlias.alias_norm.in_(sorted(norms)),
        )
    )
    for norm, alias_conf, entity in await db.execute(alias_stmt):
        ac = float(alias_conf) if alias_conf is not None else 1.0
        ec = float(entity.confidence) if entity.confidence is not None else 1.0
        rank_key = (ac, ec, -entity.id)
        cur = best.get(norm)
        if cur is None or rank_key > cur[:3]:
            best[norm] = (*rank_key, entity)

    return {norm: entry[3] for norm, entry in best.items()}


async def _resolve_leagues(
    db: AsyncSession,
    unresolved_norms: set[str],
) -> dict[str, ResolvedTrendingEntity]:
    if not unresolved_norms:
        return {}

    resolved: dict[str, ResolvedTrendingEntity] = {}
    sports_rows = (
        await db.execute(
            select(Sport.id, Sport.key, Sport.name, Sport.active).order_by(Sport.id.asc())
        )
    ).all()

    active_sports_by_key: dict[str, tuple[str, str]] = {}
    by_norm: dict[str, tuple[str, str]] = {}
    for _sid, key, name, active in sports_rows:
        if not active or not key or not name:
            continue
        active_sports_by_key[key] = (key, name)
        norm_name = normalize_trending_lookup_key(name)
        if norm_name and norm_name not in by_norm:
            by_norm[norm_name] = (key, name)
        norm_key = normalize_trending_lookup_key(key)
        if norm_key and norm_key not in by_norm:
            by_norm[norm_key] = (key, name)

    single_aliases, phrase_aliases = _load_sport_alias_maps()
    for norm in unresolved_norms:
        if norm in by_norm:
            skey, sname = by_norm[norm]
            resolved[norm] = ResolvedTrendingEntity(
                entity_key=f"league:{skey}",
                display_name=sname,
                kind="league",
            )
            continue

        tokens = tuple(norm.split())
        if tokens in phrase_aliases:
            for skey in phrase_aliases[tokens]:
                if skey in active_sports_by_key:
                    display = _PHRASE_DISPLAY_NAMES.get(
                        tokens, active_sports_by_key[skey][1]
                    )
                    resolved[norm] = ResolvedTrendingEntity(
                        entity_key=f"league:{norm}",
                        display_name=display,
                        kind="league",
                    )
                    break
            continue

        if norm in single_aliases:
            mapped_keys = [
                k for k in single_aliases[norm] if k in active_sports_by_key
            ]
            if mapped_keys:
                if norm == "wimbledon":
                    resolved[norm] = ResolvedTrendingEntity(
                        entity_key="league:wimbledon",
                        display_name="Wimbledon",
                        kind="league",
                    )
                else:
                    lead_key, lead_name = active_sports_by_key[mapped_keys[0]]
                    resolved[norm] = ResolvedTrendingEntity(
                        entity_key=f"league:{lead_key}",
                        display_name=lead_name,
                        kind="league",
                    )

    still_unresolved = unresolved_norms - resolved.keys()
    if still_unresolved:
        comp_entities = await _query_entities_by_kind(db, "competition", still_unresolved)
        for norm, entity in comp_entities.items():
            resolved[norm] = ResolvedTrendingEntity(
                entity_key=f"league:entity:{entity.id}",
                display_name=entity.canonical_name,
                kind="league",
            )

    return resolved


def _team_sort_tuple(
    *,
    tier: int,
    sport_key: str | None,
    exact_name: bool,
    team_id: int,
) -> tuple[int, int, int, int, int]:
    marquee = 0 if sport_key in _MARQUEE_SPORT_SET else 1
    sport_rank = _MARQUEE_SPORT_RANK.get(sport_key or "", 999)
    return (tier, marquee, sport_rank, 0 if exact_name else 1, team_id)


async def _resolve_teams(
    db: AsyncSession,
    unresolved_norms: set[str],
    sanitized_by_norm: dict[str, str],
) -> dict[str, ResolvedTrendingEntity]:
    if not unresolved_norms:
        return {}

    team_entities = await _query_entities_by_kind(db, "team", unresolved_norms)
    matched_entity_team_ids = sorted(
        {
            entity.source_team_id
            for entity in team_entities.values()
            if entity.source_team_id is not None
        }
    )

    # Collect strictly index-backed predicates on `teams`:
    # - `Team.id.in_(...)` -> `teams_pkey`
    # - `Team.name.ilike(...)` (len >= 3) -> `ix_teams_name_trgm` (gin_trgm_ops)
    # - `Team.alternate_names.contains([v])` (PG only) -> `ix_teams_alt_names` (jsonb_path_ops)
    predicates: list[Any] = []
    if matched_entity_team_ids:
        predicates.append(Team.id.in_(matched_entity_team_ids))

    seen_name_patterns: set[str] = set()
    for norm in unresolved_norms:
        for known_name in _ALIAS_TO_TEAM_NAMES.get(norm, ()):
            if len(known_name) >= 3 and known_name.lower() not in seen_name_patterns:
                seen_name_patterns.add(known_name.lower())
                predicates.append(Team.name.ilike(_escape_like(known_name), escape="\\"))
        toks = norm.split()
        anchor = max(toks, key=len) if toks else norm
        if len(anchor) >= 3 and anchor not in seen_name_patterns:
            seen_name_patterns.add(anchor)
            predicates.append(
                Team.name.ilike(f"%{_escape_like(anchor)}%", escape="\\")
            )

    if _is_postgresql(db):
        alt_variants_seen: set[str] = set()
        for norm in unresolved_norms:
            for variant in _smart_alt_name_variants(
                sanitized_by_norm.get(norm, norm), norm
            ):
                if variant not in alt_variants_seen:
                    alt_variants_seen.add(variant)
                    predicates.append(Team.alternate_names.contains([variant]))

    team_rows: list[Any] = []
    if predicates:
        stmt = (
            select(
                Team.id,
                Team.name,
                Team.abbreviation,
                Team.alternate_names,
                Sport.key.label("sport_key"),
            )
            .outerjoin(Sport, Team.sport_id == Sport.id)
            .where(or_(*predicates))
            .order_by(Team.id.asc())
            .limit(500)
        )
        team_rows = list((await db.execute(stmt)).all())

    prepared: list[tuple[int, str, str, str, set[str], str | None]] = []
    abbrev_marquee_counts: dict[str, int] = defaultdict(int)
    abbrev_total_counts: dict[str, int] = defaultdict(int)
    all_team_norm_names: list[str] = []

    for tid, tname, tabbrev, talts, skey in team_rows:
        if not tname:
            continue
        norm_name = normalize_trending_lookup_key(tname)
        if not norm_name:
            continue
        all_team_norm_names.append(norm_name)
        norm_abbrev = normalize_trending_lookup_key(tabbrev or "")
        if norm_abbrev:
            abbrev_total_counts[norm_abbrev] += 1
            if skey in _MARQUEE_SPORT_SET:
                abbrev_marquee_counts[norm_abbrev] += 1
        alt_norms: set[str] = {
            normalize_trending_lookup_key(a)
            for a in (talts or [])
            if isinstance(a, str) and normalize_trending_lookup_key(a)
        }
        alt_norms.update(_CURATED_AND_MAJOR_ALIASES_BY_TEAM.get((skey or "", tname), ()))
        for sf_norm, target_lower in _SHORT_FORM_TO_CANONICAL_LOWER.items():
            if norm_name == normalize_trending_lookup_key(target_lower):
                alt_norms.add(sf_norm)
        prepared.append((tid, tname, norm_name, norm_abbrev, alt_norms, skey))

    resolved: dict[str, ResolvedTrendingEntity] = {}
    for norm in unresolved_norms:
        tier0_or_1: list[tuple[tuple[int, int, int, int, int], int, str]] = []
        mascot_matches: list[tuple[tuple[int, int, int, int, int], int, str, str | None]] = []
        is_single_token = len(norm.split()) == 1
        entity_hint = team_entities.get(norm)
        hint_team_id = entity_hint.source_team_id if entity_hint is not None else None

        for tid, tname, norm_name, norm_abbrev, alt_norms, skey in prepared:
            is_exact_name = norm == norm_name
            unambig_abbrev = bool(
                norm_abbrev
                and norm == norm_abbrev
                and (
                    abbrev_marquee_counts[norm_abbrev] == 1
                    or (
                        abbrev_marquee_counts[norm_abbrev] == 0
                        and abbrev_total_counts[norm_abbrev] == 1
                    )
                )
            )
            if (
                is_exact_name
                or norm in alt_norms
                or unambig_abbrev
                or (hint_team_id is not None and tid == hint_team_id)
            ):
                tier0_or_1.append(
                    (
                        _team_sort_tuple(
                            tier=0,
                            sport_key=skey,
                            exact_name=is_exact_name,
                            team_id=tid,
                        ),
                        tid,
                        tname,
                    )
                )
                continue

            stripped = _strip_club_suffix(norm_name)
            if stripped != norm_name and stripped == norm and len(stripped.split()) >= 2:
                shares_city_prefix = any(
                    other != norm_name and other.startswith(stripped + " ")
                    for other in all_team_norm_names
                )
                if not shares_city_prefix:
                    tier0_or_1.append(
                        (
                            _team_sort_tuple(
                                tier=1,
                                sport_key=skey,
                                exact_name=False,
                                team_id=tid,
                            ),
                            tid,
                            tname,
                        )
                    )
                    continue

            if (
                is_single_token
                and len(norm) >= 4
                and norm not in _AMBIGUOUS_MASCOT_SKIP_TOKENS
            ):
                words = norm_name.split()
                if len(words) >= 2 and words[-1] == norm:
                    mascot_matches.append(
                        (
                            _team_sort_tuple(
                                tier=2,
                                sport_key=skey,
                                exact_name=False,
                                team_id=tid,
                            ),
                            tid,
                            tname,
                            skey,
                        )
                    )

        if tier0_or_1:
            tier0_or_1.sort(key=lambda item: item[0])
            _, win_id, win_name = tier0_or_1[0]
            resolved[norm] = ResolvedTrendingEntity(
                entity_key=f"team:{win_id}",
                display_name=win_name,
                kind="team",
            )
        elif mascot_matches:
            marquee_mascot = [
                m for m in mascot_matches if m[3] in _MARQUEE_SPORT_SET
            ]
            if len(marquee_mascot) == 1:
                _, win_id, win_name, _ = marquee_mascot[0]
                resolved[norm] = ResolvedTrendingEntity(
                    entity_key=f"team:{win_id}",
                    display_name=win_name,
                    kind="team",
                )
            elif not marquee_mascot and len(mascot_matches) == 1:
                _, win_id, win_name, _ = mascot_matches[0]
                resolved[norm] = ResolvedTrendingEntity(
                    entity_key=f"team:{win_id}",
                    display_name=win_name,
                    kind="team",
                )
        elif entity_hint is not None:
            ent_key = (
                f"team:{entity_hint.source_team_id}"
                if entity_hint.source_team_id is not None
                else f"team:entity:{entity_hint.id}"
            )
            resolved[norm] = ResolvedTrendingEntity(
                entity_key=ent_key,
                display_name=entity_hint.canonical_name,
                kind="team",
            )

    return resolved


async def _resolve_people(
    db: AsyncSession,
    unresolved_norms: set[str],
) -> dict[str, ResolvedTrendingEntity]:
    if not unresolved_norms:
        return {}

    person_entities = await _query_entities_by_kind(db, "person", unresolved_norms)
    return {
        norm: ResolvedTrendingEntity(
            entity_key=f"person:{entity.id}",
            display_name=entity.canonical_name,
            kind="person",
        )
        for norm, entity in person_entities.items()
    }


async def _resolve_concepts(
    db: AsyncSession,
    unresolved_norms: set[str],
) -> dict[str, ResolvedTrendingEntity]:
    if not unresolved_norms:
        return {}

    concept_entities = await _query_entities_by_kind(
        db, "event_concept", unresolved_norms
    )
    return {
        norm: ResolvedTrendingEntity(
            entity_key=f"concept:{entity.id}",
            display_name=entity.canonical_name,
            kind="event_concept",
        )
        for norm, entity in concept_entities.items()
    }


async def resolve_trending_rows(
    db: AsyncSession,
    rows: list[tuple[str, float]],
    *,
    limit: int = 5,
) -> list[tuple[str, int]]:
    """Resolve raw trending rows strictly to held indexed entities and merge duplicates."""
    if not rows or not hasattr(db, "execute"):
        return []

    norm_by_raw: dict[str, str] = {}
    sanitized_by_norm: dict[str, str] = {}
    active_norms: set[str] = set()

    for raw_query, _score in rows:
        sanitized = sanitize_trending_candidate(raw_query)
        norm = normalize_trending_lookup_key(sanitized)
        norm_by_raw[raw_query] = norm
        if sanitized and len(norm) >= 2:
            active_norms.add(norm)
            sanitized_by_norm.setdefault(norm, sanitized)

    if not active_norms:
        return []

    entity_by_norm: dict[str, ResolvedTrendingEntity] = {}
    entity_by_norm.update(await _resolve_leagues(db, active_norms))
    entity_by_norm.update(
        await _resolve_teams(
            db, active_norms - entity_by_norm.keys(), sanitized_by_norm
        )
    )
    entity_by_norm.update(
        await _resolve_people(db, active_norms - entity_by_norm.keys())
    )
    entity_by_norm.update(
        await _resolve_concepts(db, active_norms - entity_by_norm.keys())
    )

    resolved_by_query = {
        raw_query: entity_by_norm.get(norm_by_raw[raw_query])
        for raw_query, _score in rows
    }
    return merge_resolved_trending(rows, resolved_by_query, limit=limit)
