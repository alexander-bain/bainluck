"""Strict held-entity resolution for public Search Trending chips (#14324).

`GET /api/events/search/trending` previously published raw lowercased user
strings from Redis (`"los angeles fc`"`, `"lafc"`), exposing typing typos,
punctuation noise, duplicates, and arbitrary unresolved text to other readers.

This module resolves collapsed trending candidates strictly against held
entities in the database:
1. Leagues (`Sport` rows, league/tournament search aliases, `competition` entities)
2. Teams (`Team` rows + stored/curated/major aliases, `team` entities)
3. People (`person` entities + held non-generic `FuturesOutcome` subjects)
4. Event concepts & markets (`event_concept` entities + `FuturesMarket` names)

Any candidate that does not resolve cleanly to one of those is dropped.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import String, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.major_team_search import MAJOR_TEAM_QUERY_ALIASES
from app.config.team_aliases import CLUB_QUERY_SHORT_FORMS, CURATED_TEAM_ALIASES
from app.models.models import Entity, EntityAlias, FuturesMarket, FuturesOutcome, Sport, Team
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
_GENERIC_OUTCOME_WORDS: frozenset[str] = frozenset(
    {
        "yes",
        "no",
        "over",
        "under",
        "draw",
        "tie",
        "other",
        "field",
        "none",
        "neither",
        "home",
        "away",
        "all",
        "any",
        "both",
        "more",
        "less",
        "higher",
        "lower",
        "same",
        "before",
        "after",
        "true",
        "false",
    }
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
                alias_to_team_names[norm].add(team_name.lower())
                per_team_aliases[(sport_key, team_name)].add(norm)

    for (sport_key, team_name), aliases in MAJOR_TEAM_QUERY_ALIASES.items():
        for alias in aliases:
            norm = normalize_trending_lookup_key(alias)
            if norm:
                alias_to_team_names[norm].add(team_name.lower())
                per_team_aliases[(sport_key, team_name)].add(norm)

    for tokens, club_name in CLUB_QUERY_SHORT_FORMS.items():
        norm = normalize_trending_lookup_key(" ".join(tokens))
        if norm:
            alias_to_team_names[norm].add(club_name.lower())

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


def _load_sport_alias_maps() -> tuple[
    dict[str, list[str]],
    dict[tuple[str, ...], list[str]],
]:
    from app.routes.events import _SPORT_SEARCH_ALIASES, _SPORT_SEARCH_PHRASE_ALIASES

    return _SPORT_SEARCH_ALIASES, _SPORT_SEARCH_PHRASE_ALIASES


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


async def _query_entities_by_kind(
    db: AsyncSession,
    kind: str,
    norms: set[str],
) -> dict[str, Entity]:
    if not norms:
        return {}

    best: dict[str, tuple[float, float, int, Entity]] = {}

    alias_stmt = (
        select(EntityAlias.alias_norm, EntityAlias.confidence, Entity)
        .join(EntityAlias, EntityAlias.entity_id == Entity.id)
        .where(
            Entity.kind == kind,
            EntityAlias.alias_norm.in_(norms),
        )
    )
    for norm, alias_conf, entity in await db.execute(alias_stmt):
        ac = float(alias_conf) if alias_conf is not None else 1.0
        ec = float(entity.confidence) if entity.confidence is not None else 1.0
        rank_key = (ac, ec, -entity.id)
        cur = best.get(norm)
        if cur is None or rank_key > cur[:3]:
            best[norm] = (*rank_key, entity)

    # Also check canonical_name directly (useful when no EntityAlias rows were seeded).
    direct_stmt = select(Entity).where(
        Entity.kind == kind,
        func.lower(Entity.canonical_name).in_(norms),
    )
    for entity in (await db.execute(direct_stmt)).scalars():
        norm = normalize_trending_lookup_key(entity.canonical_name)
        if norm not in norms:
            continue
        ec = float(entity.confidence) if entity.confidence is not None else 1.0
        rank_key = (1.0, ec, -entity.id)
        cur = best.get(norm)
        if cur is None or rank_key > cur[:3]:
            best[norm] = (*rank_key, entity)

    return {norm: entry[3] for norm, entry in best.items()}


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
) -> dict[str, ResolvedTrendingEntity]:
    if not unresolved_norms:
        return {}

    exact_team_names: set[str] = set(unresolved_norms)
    for norm in unresolved_norms:
        exact_team_names.update(_ALIAS_TO_TEAM_NAMES.get(norm, ()))

    predicates: list[Any] = [
        func.lower(Team.name).in_(exact_team_names),
        func.lower(Team.abbreviation).in_(unresolved_norms),
    ]
    seen_tokens: set[str] = set()
    for norm in unresolved_norms:
        toks = norm.split()
        anchor = max(toks, key=len) if toks else norm
        if len(anchor) >= 3 and anchor not in seen_tokens:
            seen_tokens.add(anchor)
            esc = _escape_like(anchor)
            predicates.append(Team.name.ilike(f"%{esc}%", escape="\\"))
            predicates.append(
                cast(Team.alternate_names, String).ilike(f"%{esc}%", escape="\\")
            )

    marquee_order_sql = case(
        (Sport.key.in_(sorted(_MARQUEE_SPORT_SET)), 0),
        else_=1,
    )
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
        .order_by(marquee_order_sql, Team.id.asc())
        .limit(500)
    )
    team_rows = (await db.execute(stmt)).all()

    # Precompute normalized attributes and check abbreviation/mascot ambiguity.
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
        short_canonical = normalize_trending_lookup_key(tname)
        for sf_norm, target_lower in _SHORT_FORM_TO_CANONICAL_LOWER.items():
            if short_canonical == normalize_trending_lookup_key(target_lower):
                alt_norms.add(sf_norm)
        prepared.append((tid, tname, norm_name, norm_abbrev, alt_norms, skey))

    resolved: dict[str, ResolvedTrendingEntity] = {}
    for norm in unresolved_norms:
        tier0_or_1: list[tuple[tuple[int, int, int, int, int], int, str]] = []
        mascot_matches: list[tuple[tuple[int, int, int, int, int], int, str, str | None]] = []

        norm_tokens = norm.split()
        is_single_token = len(norm_tokens) == 1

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
            if is_exact_name or norm in alt_norms or unambig_abbrev:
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
                # Reject city prefixes like "los angeles" that prefix other held teams.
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
            # Unambiguous within marquee leagues or unique across all held teams.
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

    still_unresolved = unresolved_norms - resolved.keys()
    if still_unresolved:
        team_entities = await _query_entities_by_kind(db, "team", still_unresolved)
        for norm, entity in team_entities.items():
            ent_key = (
                f"team:{entity.source_team_id}"
                if entity.source_team_id is not None
                else f"team:entity:{entity.id}"
            )
            resolved[norm] = ResolvedTrendingEntity(
                entity_key=ent_key,
                display_name=entity.canonical_name,
                kind="team",
            )

    return resolved


async def _resolve_people(
    db: AsyncSession,
    unresolved_norms: set[str],
    sanitized_by_norm: dict[str, str],
) -> dict[str, ResolvedTrendingEntity]:
    if not unresolved_norms:
        return {}

    resolved: dict[str, ResolvedTrendingEntity] = {}
    person_entities = await _query_entities_by_kind(db, "person", unresolved_norms)
    for norm, entity in person_entities.items():
        resolved[norm] = ResolvedTrendingEntity(
            entity_key=f"person:{entity.id}",
            display_name=entity.canonical_name,
            kind="person",
        )

    still_unresolved = {
        norm
        for norm in (unresolved_norms - resolved.keys())
        if len(norm) >= 4
        and norm not in _GENERIC_OUTCOME_WORDS
        and any(ch.isalpha() for ch in norm)
    }
    if not still_unresolved:
        return resolved

    exact_variants: set[str] = set(still_unresolved)
    for norm in still_unresolved:
        san = sanitized_by_norm.get(norm, "").lower()
        if san:
            exact_variants.add(san)

    outcome_stmt = (
        select(FuturesOutcome.name)
        .join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
        .where(
            FuturesMarket.status != "cancelled",
            FuturesOutcome.team_id.is_(None),
            func.lower(FuturesOutcome.name).in_(exact_variants),
        )
        .limit(200)
    )
    for (oname,) in await db.execute(outcome_stmt):
        if not oname:
            continue
        onorm = normalize_trending_lookup_key(oname)
        if onorm in still_unresolved and onorm not in resolved:
            resolved[onorm] = ResolvedTrendingEntity(
                entity_key=f"outcome_person:{onorm}",
                display_name=oname.strip(),
                kind="person",
            )

    return resolved


async def _resolve_markets_and_concepts(
    db: AsyncSession,
    unresolved_norms: set[str],
    sanitized_by_norm: dict[str, str],
) -> dict[str, ResolvedTrendingEntity]:
    if not unresolved_norms:
        return {}

    resolved: dict[str, ResolvedTrendingEntity] = {}
    concept_entities = await _query_entities_by_kind(
        db, "event_concept", unresolved_norms
    )
    for norm, entity in concept_entities.items():
        resolved[norm] = ResolvedTrendingEntity(
            entity_key=f"concept:{entity.id}",
            display_name=entity.canonical_name,
            kind="event_concept",
        )

    still_unresolved = unresolved_norms - resolved.keys()
    if not still_unresolved:
        return resolved

    market_variants: set[str] = set()
    for norm in still_unresolved:
        market_variants.add(norm)
        market_variants.add(f"{norm}?")
        san = sanitized_by_norm.get(norm, "").lower()
        if san:
            market_variants.add(san)
            market_variants.add(f"{san}?")

    market_stmt = (
        select(FuturesMarket.id, FuturesMarket.name, FuturesMarket.status)
        .where(
            FuturesMarket.status != "cancelled",
            func.lower(FuturesMarket.name).in_(market_variants),
        )
        .order_by(
            case((FuturesMarket.status == "open", 0), else_=1),
            FuturesMarket.id.asc(),
        )
        .limit(100)
    )
    for mid, mname, _mstatus in await db.execute(market_stmt):
        if not mname:
            continue
        mnorm = normalize_trending_lookup_key(mname)
        if mnorm in still_unresolved and mnorm not in resolved:
            resolved[mnorm] = ResolvedTrendingEntity(
                entity_key=f"market:{mid}",
                display_name=mname.strip(),
                kind="market",
            )

    return resolved


async def resolve_trending_rows(
    db: AsyncSession,
    rows: list[tuple[str, float]],
    *,
    limit: int = 5,
) -> list[tuple[str, int]]:
    """Resolve raw trending rows strictly to held entities and aggregate duplicates."""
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
        await _resolve_teams(db, active_norms - entity_by_norm.keys())
    )
    entity_by_norm.update(
        await _resolve_people(
            db, active_norms - entity_by_norm.keys(), sanitized_by_norm
        )
    )
    entity_by_norm.update(
        await _resolve_markets_and_concepts(
            db, active_norms - entity_by_norm.keys(), sanitized_by_norm
        )
    )

    resolved_by_query = {
        raw_query: entity_by_norm.get(norm_by_raw[raw_query])
        for raw_query, _score in rows
    }
    return merge_resolved_trending(rows, resolved_by_query, limit=limit)
