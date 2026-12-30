"""A1 (#1020) — Universal identity-graph registry: read path + fold-in seeding.

Layer 0 of the universal-matching plan (``strategy_universal_matching_and_surfaces.md``).
This module owns two things:

1. **The read path** — ``normalize_alias`` + ``resolve_alias``/``resolve_aliases``:
   "resolve a market mention -> an :class:`Entity`" as an indexed O(1) lookup.
   The grammar adapters (A2) and the resolution engine (A4) consume this.
2. **The fold-in seed** — ``seed_from_teams`` / ``seed_competitions_from_sports``:
   populate the registry from the existing ``teams``/``sports`` tables as the
   ``team`` and ``competition`` kinds. It is **additive and idempotent** — it
   NEVER writes to ``teams`` / ``team_identity_mapping``, so existing team
   matching cannot regress (the L1-L4 audit is the guard). ``source_team_id``
   bridges a team entity back to its legacy row for the transition.

The seed writes ``alias_norm`` via the SAME ``normalize_alias`` the read path
uses — that identity is the whole point (a raw-SQL seed would diverge on
diacritics unless the ``unaccent`` extension were guaranteed, which it is not),
so seeding lives here in Python, not in the migration.
"""

from __future__ import annotations

import gzip
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    Entity,
    EntityAlias,
    Event,
    FuturesMarket,
    FuturesOutcome,
    Sport,
    Team,
    TeamIdentityMapping,
)
from app.utils.event_matcher import player_key
from app.utils.name_normalization import strip_diacritics

logger = logging.getLogger(__name__)

# Entity kinds (kept as constants so callers never pass a typo'd string).
KIND_TEAM = "team"
KIND_PERSON = "person"
KIND_EVENT_CONCEPT = "event_concept"
KIND_COMPETITION = "competition"
ENTITY_KINDS = frozenset({KIND_TEAM, KIND_PERSON, KIND_EVENT_CONCEPT, KIND_COMPETITION})

# Kinds the catalog loader (#13903) adds. ``ENTITY_KINDS`` stays the four the
# seeds and the matching engine know; nothing that reads it changes behaviour.
KIND_ORGANISATION = "organisation"
KIND_PLACE = "place"
KIND_CREATIVE_WORK = "creative_work"
CATALOG_KINDS = ENTITY_KINDS | {KIND_ORGANISATION, KIND_PLACE, KIND_CREATIVE_WORK}

# The enrichment prompt names a mention's type with its own short words
# (``team|person|org|place|work|event``) and keeps an entity ref only when the
# entity's kind equals that type. A reader that compares the two must go
# through this map, or every organisation, place and work is dropped.
_MENTION_TYPE_BY_KIND = {
    KIND_TEAM: "team",
    KIND_PERSON: "person",
    KIND_ORGANISATION: "org",
    KIND_PLACE: "place",
    KIND_CREATIVE_WORK: "work",
    KIND_EVENT_CONCEPT: "event",
    KIND_COMPETITION: "event",
}


def mention_type_for_kind(kind: Optional[str]) -> Optional[str]:
    """The enrichment's word for an entity kind, or None for a kind it has no word for."""
    return _MENTION_TYPE_BY_KIND.get(kind or "")

# Alias types (typed provenance — see EntityAlias docstring).
ALIAS_CANONICAL = "canonical"
ALIAS_COMMON_NAME = "common_name"
ALIAS_ABBREVIATION = "abbreviation"
ALIAS_SOURCE_NAME = "source_name"
ALIAS_TICKER_TOKEN = "ticker_token"

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WS = re.compile(r"\s+")


def normalize_alias(name: str | None) -> str:
    """Canonical normalization for alias matching.

    Strips diacritics, lowercases, replaces every run of non-alphanumeric
    characters with a single space, and collapses whitespace. Deterministic and
    dependency-free so the seed and the read path produce byte-identical keys.

    Examples:
        "St. Louis Cardinals"   -> "st louis cardinals"
        "Viktor Hovland"        -> "viktor hovland"
        "L.A. Lakers"           -> "l a lakers"
    """
    if not name:
        return ""
    n = strip_diacritics(name).lower()
    n = _NON_ALNUM.sub(" ", n)
    return _WS.sub(" ", n).strip()


# ---------------------------------------------------------------------------
# Read path — resolve a mention to an entity
# ---------------------------------------------------------------------------
async def resolve_alias(
    session: AsyncSession,
    alias: str,
    *,
    kind: Optional[str] = None,
    sport_key: Optional[str] = None,
) -> Optional[Entity]:
    """Resolve a single free-text mention to its :class:`Entity`, or ``None``.

    Matches on the normalized alias. ``kind`` / ``sport_key`` narrow the search
    when the caller already knows the domain (e.g. an NBA ticker → team). When
    multiple entities share a normalized alias, the highest alias-confidence,
    then entity-confidence, wins — deterministic tie-break by entity id.
    """
    norm = normalize_alias(alias)
    if not norm:
        return None

    stmt = (
        select(Entity)
        .join(EntityAlias, EntityAlias.entity_id == Entity.id)
        .where(EntityAlias.alias_norm == norm)
    )
    if kind:
        stmt = stmt.where(Entity.kind == kind)
    if sport_key:
        stmt = stmt.where(Entity.sport_key == sport_key)
    stmt = stmt.order_by(
        EntityAlias.confidence.desc().nullslast(),
        Entity.confidence.desc().nullslast(),
        Entity.id.asc(),
    ).limit(1)

    result = await session.execute(stmt)
    return result.scalars().first()


async def resolve_aliases(
    session: AsyncSession,
    aliases: Iterable[str],
    *,
    kind: Optional[str] = None,
    sport_key: Optional[str] = None,
    ambiguous_names: set[str] | None = None,
) -> dict[str, Entity]:
    """Batch variant of :func:`resolve_alias`.

    Returns a map of the ORIGINAL alias string -> resolved :class:`Entity` for
    every input that resolved. With `ambiguous_names`, report competing
    originals in that set and return only unique matches. One query.
    """
    wanted = {a: normalize_alias(a) for a in aliases}
    norms = {n for n in wanted.values() if n}
    if not norms:
        return {}

    stmt = (
        select(EntityAlias.alias_norm, EntityAlias.confidence, Entity)
        .join(EntityAlias, EntityAlias.entity_id == Entity.id)
        .where(EntityAlias.alias_norm.in_(norms))
    )
    if kind:
        stmt = stmt.where(Entity.kind == kind)
    if sport_key:
        stmt = stmt.where(Entity.sport_key == sport_key)

    # Best match per normalized alias (highest alias then entity confidence).
    best: dict[str, tuple[float, float, int, Entity]] = {}
    competing_norms: set[str] = set()
    for norm, alias_conf, entity in await session.execute(stmt):
        ac = float(alias_conf) if alias_conf is not None else 1.0
        ec = float(entity.confidence) if entity.confidence is not None else 1.0
        key = (ac, ec, -entity.id)
        cur = best.get(norm)
        if ambiguous_names is not None and cur is not None and cur[3].id != entity.id:
            competing_norms.add(norm)
        if cur is None or key > cur[:3]:
            best[norm] = (ac, ec, -entity.id, entity)

    out: dict[str, Entity] = {}
    for original, norm in wanted.items():
        hit = best.get(norm)
        if ambiguous_names is not None and norm in competing_norms:
            ambiguous_names.add(original)
        elif hit:
            out[original] = hit[3]
    return out


# ---------------------------------------------------------------------------
# Write helpers — used by the seed and (later) the A2 grammar adapters
# ---------------------------------------------------------------------------
async def add_alias(
    session: AsyncSession,
    entity_id: int,
    alias: str,
    alias_type: str,
    *,
    source: Optional[str] = None,
    confidence: float = 1.0,
) -> bool:
    """Idempotently attach a typed alias to an entity. Returns True if inserted.

    Uses ``ON CONFLICT DO NOTHING`` on the (entity, norm, type, source) unique
    constraint so re-seeding / re-annotating never duplicates or errors.
    """
    norm = normalize_alias(alias)
    if not norm:
        return False
    stmt = (
        pg_insert(EntityAlias)
        .values(
            entity_id=entity_id,
            alias=alias[:300],
            alias_norm=norm[:300],
            alias_type=alias_type,
            source=source,
            confidence=confidence,
        )
        .on_conflict_do_nothing(constraint="uq_entity_alias_norm_type_source")
    )
    result = await session.execute(stmt)
    return bool(result.rowcount)


# ---------------------------------------------------------------------------
# Fold-in seed — teams + competitions (additive, idempotent, non-destructive)
# ---------------------------------------------------------------------------
async def seed_competitions_from_sports(session: AsyncSession) -> dict[str, int]:
    """Seed one ``competition`` entity per row in ``sports`` (league/tour).

    Idempotent: skips sports that already have a competition entity (matched by
    ``sport_id``). Commits are the caller's responsibility.
    """
    stats = {"created": 0, "aliases": 0, "skipped": 0}
    existing = set(
        (
            await session.execute(
                select(Entity.sport_id).where(Entity.kind == KIND_COMPETITION)
            )
        )
        .scalars()
        .all()
    )
    sports = (await session.execute(select(Sport))).scalars().all()
    for sport in sports:
        if sport.id in existing:
            stats["skipped"] += 1
            continue
        entity = Entity(
            kind=KIND_COMPETITION,
            canonical_name=sport.name,
            sport_id=sport.id,
            sport_key=sport.key,
            entity_metadata={"group": sport.group, "active": sport.active},
        )
        session.add(entity)
        await session.flush()
        stats["created"] += 1
        for value, atype in ((sport.name, ALIAS_CANONICAL), (sport.key, ALIAS_SOURCE_NAME)):
            if value and await add_alias(
                session, entity.id, value, atype, source="seed_sports"
            ):
                stats["aliases"] += 1
    return stats


async def seed_from_teams(
    session: AsyncSession, *, batch_size: int = 500
) -> dict[str, int]:
    """Fold the ``teams`` table into the registry as ``team`` entities.

    For every team without an entity yet (matched by ``source_team_id``), create
    a ``team`` entity and typed aliases from: the team name (canonical), the
    abbreviation, every ``alternate_names`` array element (common_name), and
    every distinct ``team_identity_mapping.source_name`` (source_name, tagged
    with the originating source). Additive and idempotent — ``teams`` and
    ``team_identity_mapping`` are read-only here, so existing team matching is
    untouched.
    """
    stats = {"created": 0, "aliases": 0, "skipped": 0}

    # Sport id -> key, so team entities carry a denormalized sport_key.
    sport_keys = {
        sid: skey
        for sid, skey in await session.execute(select(Sport.id, Sport.key))
    }
    already = set(
        (
            await session.execute(
                select(Entity.source_team_id).where(
                    Entity.kind == KIND_TEAM, Entity.source_team_id.isnot(None)
                )
            )
        )
        .scalars()
        .all()
    )

    offset = 0
    while True:
        teams = (
            (
                await session.execute(
                    select(Team).order_by(Team.id).offset(offset).limit(batch_size)
                )
            )
            .scalars()
            .all()
        )
        if not teams:
            break
        offset += batch_size

        for team in teams:
            if team.id in already:
                stats["skipped"] += 1
                continue
            entity = Entity(
                kind=KIND_TEAM,
                canonical_name=team.name,
                slug=team.slug,
                sport_id=team.sport_id,
                sport_key=sport_keys.get(team.sport_id),
                source_team_id=team.id,
                entity_metadata={
                    "abbreviation": team.abbreviation,
                    "espn_id": team.espn_id,
                    "location": team.location,
                },
            )
            session.add(entity)
            await session.flush()
            stats["created"] += 1

            # Aliases: canonical name, abbreviation, alternate names.
            if await add_alias(
                session, entity.id, team.name, ALIAS_CANONICAL, source="seed_teams"
            ):
                stats["aliases"] += 1
            if team.abbreviation and await add_alias(
                session,
                entity.id,
                team.abbreviation,
                ALIAS_ABBREVIATION,
                source="seed_teams",
            ):
                stats["aliases"] += 1
            alt = team.alternate_names
            if isinstance(alt, list):
                for name in alt:
                    if isinstance(name, str) and await add_alias(
                        session, entity.id, name, ALIAS_COMMON_NAME, source="seed_teams"
                    ):
                        stats["aliases"] += 1

        await session.flush()

    # team_identity_mapping.source_name -> source_name aliases, tagged by source.
    tim_rows = await session.execute(
        select(
            TeamIdentityMapping.team_id,
            TeamIdentityMapping.source,
            TeamIdentityMapping.source_name,
        ).where(TeamIdentityMapping.source_name.isnot(None))
    )
    team_to_entity = {
        stid: eid
        for eid, stid in await session.execute(
            select(Entity.id, Entity.source_team_id).where(
                Entity.kind == KIND_TEAM, Entity.source_team_id.isnot(None)
            )
        )
    }
    for team_id, source, source_name in tim_rows:
        entity_id = team_to_entity.get(team_id)
        if not entity_id or not source_name:
            continue
        if await add_alias(
            session,
            entity_id,
            source_name,
            ALIAS_SOURCE_NAME,
            source=source or "team_identity_mapping",
        ):
            stats["aliases"] += 1

    return stats


# ---------------------------------------------------------------------------
# Person fold-in seed — fighters / players / golfers / drivers (A1 "person" kind)
# ---------------------------------------------------------------------------
# Individual (non-team) sports: the two "teams" on an event ARE the two people,
# and a futures field's outcomes ARE the competitors. Matched loosely (prefix or
# substring) because sport keys vary (mma_mixed_martial_arts, tennis_atp, golf_*).
_PERSON_SPORT_PREFIXES = (
    "mma", "boxing", "tennis", "golf", "motorsport", "formula", "nascar",
    "cycling", "ufc", "atp", "wta", "pga", "liv",
)

# Field placeholders that are not people — never seed these as person entities.
_NON_PERSON_FIELD_NAMES = frozenset({
    "yes", "no", "the field", "field", "other", "none", "no winner", "draw",
    "tie", "over", "under", "any other", "no other", "another player",
})

# Connectives that put MORE THAN ONE competitor in a single outcome name. A leg
# like "Jon Rahm beats McIlroy and Spieth" is a market leg, not a person, and
# folding it in mints ``person`` aliases ("spieth") that point at a composite
# subject — the equivalence failure #4458 is about.
_MULTI_COMPETITOR_MARKERS = (" beats ", " vs ", " vs. ", " defeats ")


def is_plausible_person_name(name: str) -> bool:
    """True when ``name`` could be ONE competitor; False for a market leg.

    ``seed_persons_from_futures_fields`` reads its names from the same
    ``futures_outcomes.name`` column the real entrants come from, on the premise
    that golf and motorsport fields are "unambiguously people". Measured on
    production 2026-09-10, that premise is false for **4,913 of 7,471** (65.8 %)
    of the persons that seed produced. Three shapes account for it:

    * **margin / round ladders** — "1+ strokes", "Exactly 5 strokes",
      "R1: Justin Rose under 73.5 strokes", "Above 13500". Every one carries a
      digit, and :func:`player_key` takes the LAST token, so 1,450 of them
      collapse onto the single alias ``strokes`` and 1,124 onto ``round``.
    * **head-to-head legs** — "Jon Rahm beats McIlroy and Spieth" (3,114 rows),
      one ``person`` row naming two or three distinct players.
    * **scoring placeholders** — "Cut Line: Even par (E)", whose surname alias is
      the single letter ``e``.

    THE DIGIT RULE IS SAFE, MEASURED, NOT ASSUMED. The control population is the
    7,209 persons seeded from EVENTS, where a name is a real competitor: exactly
    **5** carry a digit, and all five are themselves pollution ("2027 Ryder Cup",
    "Racing 92", "Nanterre 92", "Manny Pacquiao 2", "Feb 26"). So the rule has no
    known false positive — it removes only rows that should never have existed.

    Deliberately NOT rejected: a legitimately colliding surname. "Michael Kim"
    and "Danny Lee" are real people whose keys collide with 70 and 39 others;
    that is the genuine same-name problem and it is resolved by narrowing and
    honest refusal at READ time, never by refusing to seed a real competitor.
    """
    norm = normalize_alias(name)
    if not norm or norm in _NON_PERSON_FIELD_NAMES or len(norm) < 3:
        return False
    if any(ch.isdigit() for ch in norm):
        return False
    padded = f" {norm} "
    return not any(m in padded for m in _MULTI_COMPETITOR_MARKERS)


def _is_person_sport_key(key: Optional[str]) -> bool:
    k = (key or "").lower()
    return any(k.startswith(p) or p in k for p in _PERSON_SPORT_PREFIXES)


def _person_ref(sport_key: Optional[str], norm: str) -> str:
    """Stable dedup anchor for a person entity: ``person:<sport_key>:<norm>``.

    Bucketed by sport_key so a golfer and a footballer named "John Smith" stay
    distinct, and a re-run skips already-seeded persons idempotently.
    """
    return f"person:{(sport_key or '').lower()}:{norm}"[:200]


async def _upsert_person(
    session: AsyncSession,
    *,
    name: str,
    sport_id: Optional[int],
    sport_key: Optional[str],
    existing_refs: set[str],
    source: str,
) -> tuple[int, int]:
    """Create one ``person`` entity + canonical & surname aliases if new.

    Returns ``(entities_created, aliases_created)``. Idempotent via
    ``existing_refs`` (the set of person ``external_ref``s seen so far — mutated
    in place). The surname alias (``player_key`` — the SAME key the engine's
    entrant-set / signature machinery uses) is what bridges a market that names a
    competitor by surname only ("Abdullayev") to an event that carries the full
    name ("Tahir Abdullayev"). It is deliberately lower-confidence than the
    canonical alias so a full-name match always outranks a bare-surname collision.
    """
    norm = normalize_alias(name)
    if not is_plausible_person_name(name):
        return (0, 0)
    ref = _person_ref(sport_key, norm)
    if ref in existing_refs:
        return (0, 0)
    existing_refs.add(ref)

    entity = Entity(
        kind=KIND_PERSON,
        canonical_name=name.strip()[:300],
        sport_id=sport_id,
        sport_key=sport_key,
        external_ref=ref,
        confidence=0.9,
        entity_metadata={"seed_source": source},
    )
    session.add(entity)
    await session.flush()

    aliases = 0
    if await add_alias(
        session, entity.id, name, ALIAS_CANONICAL, source=source, confidence=1.0
    ):
        aliases += 1
    # The surname is DERIVED (last token), so the guards on the full name do not
    # cover it: "Cut Line: Even par (E)" carries no digit yet keys to "e". A
    # one-character or placeholder key is not a surname, and as an alias it would
    # equate every row that happens to end in that token.
    surname = player_key(name)
    if (
        surname
        and surname != norm
        and len(surname) >= 2
        and surname not in _NON_PERSON_FIELD_NAMES
        and await add_alias(
            session, entity.id, surname, ALIAS_COMMON_NAME,
            source=source, confidence=0.6,
        )
    ):
        aliases += 1
    return (1, aliases)


async def _existing_person_refs(session: AsyncSession) -> set[str]:
    """Every person dedup anchor in use, including the ones a promotion retired.

    ``promote`` moves a person's ``external_ref`` to a public id and keeps the
    old ``person:<sport_key>:<norm>`` anchor in ``entity_metadata.former_refs``.
    The seeds dedup on the anchor, so they must see it there too: otherwise a
    re-run of the same seed makes a second row for the same person, the name
    stops resolving, and taking the promotion back collides with that row.
    """
    refs = set(
        (
            await session.execute(
                select(Entity.external_ref).where(
                    Entity.kind == KIND_PERSON, Entity.external_ref.isnot(None)
                )
            )
        )
        .scalars()
        .all()
    )
    former_lists = (
        await session.execute(
            select(Entity.entity_metadata["former_refs"]).where(
                Entity.kind == KIND_PERSON,
                Entity.entity_metadata.has_key("former_refs"),  # noqa: W601 (JSONB ?)
            )
        )
    ).scalars()
    for former in former_lists:
        refs.update(r for r in former or [] if isinstance(r, str))
    return refs


async def seed_persons_from_events(
    session: AsyncSession, *, batch_size: int = 1000, commit_each: bool = False
) -> dict[str, int]:
    """Fold individual-sport EVENTS into the registry as ``person`` entities.

    For an event in an individual sport (MMA/boxing/tennis/motorsport), the
    ``home_team_name`` / ``away_team_name`` ARE the two competitors (people), not
    teams. Create a person entity + canonical & surname aliases per distinct
    ``(sport_key, name)``. Additive & idempotent (persons matched by
    ``external_ref``); reads ``events`` / ``sports`` only — never writes them, so
    existing team/event matching cannot regress.

    ``commit_each`` commits per batch so a very large fold-in persists
    incrementally (never one multi-hundred-thousand-row transaction that can time
    out or OOM a dyno) and a re-run resumes via the idempotency guard. Left False
    for the dry-run path, which rolls the whole session back.
    """
    stats = {"created": 0, "aliases": 0, "events_scanned": 0}
    existing_refs = await _existing_person_refs(session)

    person_sports = {
        sid: skey
        for sid, skey in await session.execute(select(Sport.id, Sport.key))
        if _is_person_sport_key(skey)
    }
    if not person_sports:
        return stats
    sport_ids = list(person_sports.keys())

    offset = 0
    while True:
        rows = (
            await session.execute(
                select(
                    Event.sport_id, Event.home_team_name, Event.away_team_name
                )
                .where(Event.sport_id.in_(sport_ids))
                .order_by(Event.id)
                .offset(offset)
                .limit(batch_size)
            )
        ).all()
        if not rows:
            break
        offset += batch_size
        for sport_id, home, away in rows:
            stats["events_scanned"] += 1
            skey = person_sports.get(sport_id)
            for name in (home, away):
                if not isinstance(name, str) or not name.strip():
                    continue
                c, a = await _upsert_person(
                    session,
                    name=name,
                    sport_id=sport_id,
                    sport_key=skey,
                    existing_refs=existing_refs,
                    source="seed_persons_events",
                )
                stats["created"] += c
                stats["aliases"] += a
        await (session.commit() if commit_each else session.flush())
    return stats


async def seed_persons_from_futures_fields(
    session: AsyncSession,
    *,
    batch_size: int = 2000,
    categories: tuple[str, ...] = ("golf", "motorsports"),
    commit_each: bool = False,
) -> dict[str, int]:
    """Fold person entrant-FIELDS from futures outcomes into ``person`` entities.

    Scoped to categories whose outcomes are unambiguously people: golf winner /
    make-cut / matchup fields and motorsport driver fields. (Tennis persons come
    from ``seed_persons_from_events``; award nominees are intentionally deferred —
    a Best-Actor nominee vs a Best-Picture title needs per-market typing, not a
    blanket fold-in.) Additive & idempotent; reads ``futures_*`` only.
    ``commit_each`` commits per batch (see :func:`seed_persons_from_events`).
    """
    stats = {"created": 0, "aliases": 0, "outcomes_scanned": 0}
    existing_refs = await _existing_person_refs(session)

    offset = 0
    while True:
        rows = (
            await session.execute(
                select(FuturesOutcome.name, FuturesMarket.llm_sport_category)
                .join(FuturesMarket, FuturesMarket.id == FuturesOutcome.market_id)
                .where(FuturesMarket.llm_sport_category.in_(list(categories)))
                .order_by(FuturesOutcome.id)
                .offset(offset)
                .limit(batch_size)
            )
        ).all()
        if not rows:
            break
        offset += batch_size
        for name, category in rows:
            stats["outcomes_scanned"] += 1
            if not isinstance(name, str) or not name.strip():
                continue
            c, a = await _upsert_person(
                session,
                name=name,
                sport_id=None,
                sport_key=category,
                existing_refs=existing_refs,
                source="seed_persons_futures",
            )
            stats["created"] += c
            stats["aliases"] += a
        await (session.commit() if commit_each else session.flush())
    return stats


# ---------------------------------------------------------------------------
# Canonicalization — merge same-family duplicate entities (A1 #175 Item 1)
# ---------------------------------------------------------------------------
# The person dedup anchor is ``person:<sport_key>:<norm>`` and the seeds feed it
# TWO sport_key sources (``Sport.key`` from events, ``llm_sport_category`` from
# futures fields). Tennis, whose events span a distinct sport key per tournament
# edition, therefore multiplies: one entity per sport_key for the SAME player
# ("Alexandra Eala" ×15). Teams inherit their own dups from the legacy ``teams``
# table. ``scripts/audit_entity_dups.py`` censuses this population; this is the
# FIX it enables. See that census for the SAFE/RISKY split rationale.

# The sport "family" is the first underscore-delimited segment of the sport_key
# (tennis_atp / tennis_wta / tennis_wimbledon → "tennis"). Copies that all share
# a family are same-sport edition dups (safe to collapse into one entity); copies
# spanning families are cross-sport homonyms ("John Smith" the golfer vs. the
# footballer) — the sport_key bucket exists precisely to keep those apart, so a
# blind (kind, canonical_name) merge would fuse two distinct people. RISKY groups
# are deliberately LEFT ALONE.
_FAMILY_SQL = "split_part(lower(coalesce(sport_key, '')), '_', 1)"


async def canonicalize_entities(
    session: AsyncSession,
    *,
    kinds: tuple[str, ...] = (KIND_PERSON, KIND_TEAM),
    dry_run: bool = False,
    commit_each: bool = True,
) -> dict[str, int]:
    """Merge SAFE same-family duplicate entities into one canonical entity.

    A ``(kind, canonical_name)`` group is SAFE to merge when every copy sits in
    ONE sport family (see ``_FAMILY_SQL``): collapsing edition-multiplied copies
    of the SAME real person/team into a single entity drops no distinct
    real-world participant. For each safe group the lowest-id entity SURVIVES;
    every other copy's aliases REPOINT to it (idempotently — ``ON CONFLICT DO
    NOTHING`` on the alias uniqueness constraint drops the exact duplicates), the
    union of merged sport_keys is recorded on the survivor's metadata under
    ``canonical_sport_keys`` (so edition scoping is preserved, not lost), and the
    now-emptied duplicate entities are deleted (their leftover aliases cascade).

    Additive-first + census-gated: aliases move BEFORE any entity is deleted, and
    only same-family groups are touched — cross-family homonyms are left apart.
    Idempotent: a re-run finds no group with >1 copy (0 merges). ``dry_run``
    counts what WOULD merge without writing. ``commit_each`` commits per group so
    a very large pass persists incrementally and a soft-time-limit overrun leaves
    committed progress intact (mirrors the seeds).
    """
    import json

    from sqlalchemy import bindparam, cast, delete, func, literal, text, update
    from sqlalchemy.dialects.postgresql import JSONB

    stats = {
        "groups_merged": 0,
        "entities_removed": 0,
        "aliases_repointed": 0,
        "risky_skipped": 0,
        "dry_run": int(dry_run),
    }

    for kind in kinds:
        # SAFE groups only: >1 copy AND every copy in one family. The RISKY
        # count (families > 1) is reported so the census stays visible.
        group_rows = (
            await session.execute(
                text(
                    "SELECT canonical_name, count(*) AS copies, "
                    f"count(DISTINCT {_FAMILY_SQL}) AS families "
                    "FROM entities WHERE kind = :kind "
                    "GROUP BY canonical_name HAVING count(*) > 1"
                ),
                {"kind": kind},
            )
        ).all()

        for canonical_name, copies, families in group_rows:
            if families > 1:
                stats["risky_skipped"] += 1
                continue

            # Load the group's entity ids (deterministic: lowest id survives).
            ids = (
                (
                    await session.execute(
                        select(Entity.id)
                        .where(Entity.kind == kind, Entity.canonical_name == canonical_name)
                        .order_by(Entity.id.asc())
                    )
                )
                .scalars()
                .all()
            )
            if len(ids) < 2:
                continue  # raced away since the census query
            survivor, dups = ids[0], ids[1:]

            if dry_run:
                stats["groups_merged"] += 1
                stats["entities_removed"] += len(dups)
                continue

            # 1. Repoint aliases (additive): copy every dup alias onto the
            #    survivor, dropping exact duplicates via the unique constraint.
            ins = text(
                "INSERT INTO entity_aliases "
                "(entity_id, alias, alias_norm, alias_type, source, confidence, created_at) "
                "SELECT :survivor, alias, alias_norm, alias_type, source, confidence, now() "
                "FROM entity_aliases WHERE entity_id = ANY(:dups) "
                "ON CONFLICT ON CONSTRAINT uq_entity_alias_norm_type_source DO NOTHING"
            ).bindparams(bindparam("dups", value=dups))
            res = await session.execute(ins, {"survivor": survivor})
            stats["aliases_repointed"] += int(res.rowcount or 0)

            # 2. Preserve edition scoping: record the union of the group's
            #    sport_keys on the survivor's metadata (JSONB || per gotcha #4).
            keys = sorted(
                {
                    k
                    for k in (
                        await session.execute(
                            select(Entity.sport_key)
                            .where(Entity.id.in_(ids))
                            .where(Entity.sport_key.isnot(None))
                        )
                    ).scalars()
                }
            )
            if keys:
                await session.execute(
                    update(Entity)
                    .where(Entity.id == survivor)
                    .values(
                        entity_metadata=func.coalesce(
                            Entity.entity_metadata, cast(literal("{}"), JSONB)
                        ).op("||")(
                            func.jsonb_build_object(
                                "canonical_sport_keys",
                                cast(literal(json.dumps(keys)), JSONB),
                            )
                        )
                    )
                )

            # 3. Delete the now-empty dup entities (leftover aliases cascade).
            await session.execute(delete(Entity).where(Entity.id.in_(dups)))

            stats["groups_merged"] += 1
            stats["entities_removed"] += len(dups)
            if commit_each:
                await session.commit()

    if not dry_run and not commit_each:
        await session.commit()
    return stats


async def registry_counts(session: AsyncSession) -> dict[str, int]:
    """Return quick coverage counts for reporting / audit ("registry queryable")."""
    by_kind = {
        kind: count
        for kind, count in await session.execute(
            select(Entity.kind, func.count()).group_by(Entity.kind)
        )
    }
    total_aliases = (
        await session.execute(select(func.count()).select_from(EntityAlias))
    ).scalar_one()
    return {
        "entities_total": sum(by_kind.values()),
        "aliases_total": int(total_aliases),
        **{f"kind_{k}": v for k, v in by_kind.items()},
    }


# ---------------------------------------------------------------------------
# Catalog loader (#13903) — public items and our own entities, from a file
# ---------------------------------------------------------------------------
# The seeds above read the product's own tables. This loader reads a catalog
# FILE built offline (research/…/linker_13903): public items the linker tied to
# a market, and entities of our own for names no public item was found for.
#
# Three rules shape everything below.
#
# 1. **Nothing that resolves today may stop resolving.** ``resolve_aliases``
#    returns nothing for a name two entities share ("ambiguity is unresolved,
#    not a guess"). Loading a place called "Georgia" beside the team "Georgia"
#    would silently turn a working name into an unresolved one. So a name an
#    entity already in the registry carries is NOT loaded: it is reported, for a
#    person to rule. If the name is the row's own main name the whole row is
#    skipped, because an entity nobody can reach by its name is noise.
#    The one exception is asked for row by row: ``"no_alias": true`` makes the
#    entity with NO name in ``entity_aliases``, whatever the registry holds. It
#    is for a thing whose only name another KIND holds (the country France, and
#    a team called France): its markets reach it by id, and "France" goes on
#    resolving exactly as it did. A name its OWN kind holds still stops the row,
#    because that is how one real thing ends up as two entities.
# 2. **Some names are never tied by name alone.** ``MUST_NOT_LINK_BY_NAME`` is
#    the epic's list (#13897): its first entry, George Russell, is an F1 driver
#    and a musician. No row may put such a name into the registry.
# 3. **Every row can be taken back.** An entity carries
#    ``entity_metadata.loaded_by = "cu13903:<batch>"`` and its names carry
#    ``source = "cu13903:<batch>"``. ``remove_catalog_batch`` undoes one batch.
#
# The decision is a pure function (``plan_catalog_load``) so the guards are
# tested without a database. ``seed_from_catalog`` only reads the registry's
# state for the names in the file, calls the planner, and writes what it says.
# ``dry_run`` is the default everywhere: writing is opt-in.
CATALOG_TAG_PREFIX = "cu13903"
MUST_NOT_LINK_BY_NAME = frozenset({"george russell"})

_PUBLIC_REF = re.compile(r"^wikidata:Q[1-9][0-9]*$")
_OWN_REF = re.compile(r"^(?:bl|person):[^\s]+(?: [^\s]+)*$")
_BATCH = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

# Why a row or a name was not loaded. The strings are the report's keys.
SKIP_INVALID = "invalid_row"
SKIP_DUPLICATE = "same_ref_twice_in_file"
SKIP_LOADED = "already_loaded"
SKIP_MUST_NOT = "must_not_link_by_name"
SKIP_IN_FILE = "name_shared_inside_the_file"
SKIP_OTHER_KIND = "name_held_by_another_kind"
SKIP_SAME_KIND = "name_held_by_the_same_kind"
SKIP_NO_ALIAS = "row_asks_for_no_name"  # a second name on a ``no_alias`` row

_PUBLIC_CONFIDENCE = (1.0, 1.0, 0.9)  # entity, its main name, its other names
_OWN_CONFIDENCE = (0.7, 0.7, 0.6)  # lower, so a public item wins any tie


def catalog_tag(batch: str) -> str:
    """``cu13903:<batch>``: the undo tag on every row one load makes."""
    if not isinstance(batch, str) or not _BATCH.match(batch):
        raise ValueError(
            "a batch is 1-32 lower-case letters, digits or hyphens, e.g. '20261226-a'"
        )
    return f"{CATALOG_TAG_PREFIX}:{batch}"


def public_ref(public_id: str) -> str:
    """``Q42`` or ``wikidata:Q42`` -> ``wikidata:Q42``; anything else is refused."""
    text = (public_id or "").strip()
    if re.fullmatch(r"Q[1-9][0-9]*", text):
        text = f"wikidata:{text}"
    if not _PUBLIC_REF.match(text):
        raise ValueError("a public id looks like 'Q42' or 'wikidata:Q42'")
    return text


@dataclass(frozen=True)
class Holder:
    """An entity already in the registry that carries a name the file also has."""

    entity_id: int
    kind: str
    external_ref: Optional[str]


@dataclass
class PlannedEntity:
    """One entity the load will make, with the names that survived the guards."""

    kind: str
    name: str
    ref: str
    provisional: bool
    sport_key: Optional[str]
    names: list[str]  # empty when the row asks for ``no_alias``
    metadata: dict[str, Any]


@dataclass
class CatalogPlan:
    """What a load would do. Plain data: safe to log, compare and test."""

    create: list[PlannedEntity] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    names_dropped: list[dict[str, Any]] = field(default_factory=list)
    rows_read: int = 0

    def summary(self) -> dict[str, Any]:
        """Counts for the task result. Loud on purpose: zero is a result, and it is said."""
        by_reason: dict[str, int] = {}
        for item in self.skipped:
            by_reason[item["why"]] = by_reason.get(item["why"], 0) + 1
        dropped: dict[str, int] = {}
        for item in self.names_dropped:
            dropped[item["why"]] = dropped.get(item["why"], 0) + 1
        return {
            "rows_read": self.rows_read,
            "entities_to_make": len(self.create),
            "names_to_make": sum(len(e.names) for e in self.create),
            "entities_without_a_name": sum(1 for e in self.create if not e.names),
            "rows_skipped": len(self.skipped),
            "rows_skipped_by_reason": dict(sorted(by_reason.items())),
            "names_dropped": len(self.names_dropped),
            "names_dropped_by_reason": dict(sorted(dropped.items())),
        }


def _clean_names(row: dict[str, Any]) -> list[str]:
    """The row's main name first, then its other names, one per normalised form."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in [row.get("name"), *(row.get("names") or [])]:
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        norm = normalize_alias(text)
        if text and norm and norm not in seen:
            seen.add(norm)
            out.append(text[:300])
    return out


def _row_problem(row: Any) -> Optional[str]:
    """Why a catalog row cannot be read at all, or None."""
    if not isinstance(row, dict):
        return "not an object"
    kind, ref, name = row.get("kind"), row.get("ref"), row.get("name")
    if kind not in CATALOG_KINDS:
        return f"kind {kind!r} is not a catalog kind"
    if not isinstance(name, str) or not normalize_alias(name):
        return "no name"
    if not isinstance(ref, str) or len(ref) > 200:
        return "no ref, or one longer than the column"
    provisional = bool(row.get("provisional"))
    if provisional and not _OWN_REF.match(ref):
        return "an entity of our own needs a 'bl:' or 'person:' ref"
    if not provisional and not _PUBLIC_REF.match(ref):
        return "a public item needs a 'wikidata:Q…' ref"
    if row.get("names") is not None and not isinstance(row.get("names"), list):
        return "names is not a list"
    if not isinstance(row.get("no_alias", False), bool):
        return "no_alias is not true or false"
    return None


def _own_kind_block(
    row: dict[str, Any],
    *,
    holders: dict[str, list[Holder]],
    unnamed: dict[tuple[str, str], list[Holder]],
    named_rows: dict[tuple[str, str], set[str]],
    unnamed_rows: dict[tuple[str, str], set[str]],
) -> Optional[dict[str, Any]]:
    """What of the row's OWN kind stops its main name, or None.

    For a ``no_alias`` row this is the whole guard. For any other row it adds the
    one thing the name guard cannot see: an entity of its kind and name that no
    name leads to, in the registry (``unnamed``) or asked for in this file
    (``unnamed_rows``). Without it a second "France" the country could be made.
    """
    kind, ref, no_alias = row["kind"], row["ref"], row.get("no_alias", False)
    norm = normalize_alias(row["name"])
    base = {"ref": ref, "kind": kind, "name": row["name"].strip()[:300]}
    if norm in MUST_NOT_LINK_BY_NAME:
        return {"why": SKIP_MUST_NOT, **base}
    alike = unnamed_rows.get((kind, norm), set())
    held = list(unnamed.get((kind, norm), ()))
    if no_alias:
        alike = alike | named_rows.get((kind, norm), set())
        held += [h for h in holders.get(norm, ()) if h.kind == kind]
    if alike - {ref}:
        return {"why": SKIP_IN_FILE, **base, "refs": sorted(alike | {ref})}
    held = [h for h in held if h.external_ref != ref]
    if held:
        held_by = sorted({(h.entity_id, h.kind) for h in held})
        return {"why": SKIP_SAME_KIND, **base, "held_by": held_by}
    return None


def plan_catalog_load(
    rows: Iterable[Any],
    *,
    holders: dict[str, list[Holder]],
    loaded_refs: set[tuple[str, str]],
    unnamed: Optional[dict[tuple[str, str], list[Holder]]] = None,
) -> CatalogPlan:
    """Decide, without touching a database, what a catalog file may load.

    ``holders`` maps a normalised name to the entities that already carry it;
    ``loaded_refs`` is the ``(kind, external_ref)`` pairs already in the
    registry. Both are a snapshot taken by the caller for the names and refs in
    the file (never the whole alias table: it does not fit the worker).
    ``unnamed`` maps ``(kind, normalised name)`` to the entities earlier
    ``no_alias`` rows made: no name leads to them, so ``holders`` cannot show them.

    A ``no_alias`` row is planned with no name at all. It claims none, so it
    never blocks another row's; only its own kind can stop it.

    The same file planned twice against the state the first load left makes
    nothing the second time, whatever the order of its rows: a name two rows of
    the file share stays blocked on every run, including when one of the two
    was loaded without it.
    """
    plan = CatalogPlan()
    readable: list[dict[str, Any]] = []
    refs_in_file: set[tuple[str, str]] = set()
    for row in rows:
        plan.rows_read += 1
        problem = _row_problem(row)
        if problem:
            plan.skipped.append(
                {"why": SKIP_INVALID, "detail": problem, "row": plan.rows_read}
            )
            continue
        key = (row["kind"], row["ref"])
        if key in refs_in_file:
            plan.skipped.append(
                {"why": SKIP_DUPLICATE, "ref": row["ref"], "name": row["name"]}
            )
            continue
        refs_in_file.add(key)
        readable.append(row)

    # A name two rows of the file share is ambiguous the moment both are loaded.
    # A row that is ALREADY loaded still claims its names here: on the first run
    # a shared second name is dropped from the row that loads, so the registry
    # no longer shows the clash. Leaving loaded rows out would let a retry hand
    # that name to the row the first run skipped, without anyone ruling on it.
    carriers: dict[str, set[str]] = {}
    named_rows: dict[tuple[str, str], set[str]] = {}
    unnamed_rows: dict[tuple[str, str], set[str]] = {}
    for row in readable:
        if row.get("no_alias"):
            key = (row["kind"], normalize_alias(row["name"]))
            unnamed_rows.setdefault(key, set()).add(row["ref"])
            continue
        for name in _clean_names(row):
            norm = normalize_alias(name)
            carriers.setdefault(norm, set()).add(row["ref"])
            named_rows.setdefault((row["kind"], norm), set()).add(row["ref"])

    for row in readable:
        kind, ref = row["kind"], row["ref"]
        if (kind, ref) in loaded_refs:
            plan.skipped.append({"why": SKIP_LOADED, "ref": ref, "name": row["name"]})
            continue
        no_alias = row.get("no_alias", False)
        kept: list[str] = []
        main_blocked = _own_kind_block(
            row,
            holders=holders,
            unnamed=unnamed or {},
            named_rows=named_rows,
            unnamed_rows=unnamed_rows,
        )
        names = [] if main_blocked is not None else _clean_names(row)
        if no_alias:
            for name in names[1:]:  # said, not lost: the file asked for them
                second = {"why": SKIP_NO_ALIAS, "ref": ref, "kind": kind, "name": name}
                plan.names_dropped.append(second)
            names = []
        for position, name in enumerate(names):
            norm = normalize_alias(name)
            others = [h for h in holders.get(norm, ()) if h.external_ref != ref]
            why: Optional[str] = None
            detail: dict[str, Any] = {}
            if norm in MUST_NOT_LINK_BY_NAME:
                why = SKIP_MUST_NOT
            elif len(carriers.get(norm, ())) > 1:
                why = SKIP_IN_FILE
                detail = {"refs": sorted(carriers[norm])}
            elif any(h.kind != kind for h in others):
                why = SKIP_OTHER_KIND
                detail = {"held_by": sorted({(h.entity_id, h.kind) for h in others})}
            elif others:
                why = SKIP_SAME_KIND
                detail = {"held_by": sorted({(h.entity_id, h.kind) for h in others})}
            if why is None:
                kept.append(name)
                continue
            dropped = {"why": why, "ref": ref, "kind": kind, "name": name, **detail}
            if position == 0:
                main_blocked = dropped
                break
            plan.names_dropped.append(dropped)
        if main_blocked is not None:
            # The row's own name cannot be loaded: nothing of the row is.
            plan.skipped.append(main_blocked)
            continue
        provisional = bool(row.get("provisional"))
        metadata: dict[str, Any] = {"provisional": provisional}
        if no_alias:
            metadata["no_alias"] = True
        for key in ("scope", "typed_by", "group", "catalog_source"):
            if row.get(key):
                metadata[key] = row[key]
        if isinstance(row.get("first_markets"), list):
            metadata["first_markets"] = [int(m) for m in row["first_markets"][:10]]
        plan.create.append(
            PlannedEntity(
                kind=kind,
                name=row["name"].strip()[:300],
                ref=ref,
                provisional=provisional,
                sport_key=row.get("sport_key") or None,
                names=kept,
                metadata=metadata,
            )
        )
    return plan


def read_catalog(path: str) -> list[Any]:
    """Read a catalog file: one JSON object per line, ``.gz`` or plain."""
    opener = gzip.open if str(path).endswith(".gz") else open
    rows: list[Any] = []
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


_SNAPSHOT_CHUNK = 500
_WRITE_CHUNK = 200


def _chunks(items: list, size: int) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def _registry_snapshot(
    session: AsyncSession, norms: set[str], refs: set[str]
) -> tuple[dict[str, list[Holder]], set[tuple[str, str]]]:
    """Who already carries these names, and which of these refs already exist.

    Indexed look-ups in chunks. ``entity_aliases`` is never preloaded (the
    background dyno is 512 MB; see ``_resolve_entity_refs``), and nothing but
    plain values leaves this function (gotcha #6).
    """
    holders: dict[str, list[Holder]] = {}
    for chunk in _chunks(sorted(norms), _SNAPSHOT_CHUNK):
        result = await session.execute(
            select(EntityAlias.alias_norm, Entity.id, Entity.kind, Entity.external_ref)
            .join(Entity, Entity.id == EntityAlias.entity_id)
            .where(EntityAlias.alias_norm.in_(chunk))
        )
        for norm, entity_id, kind, external_ref in result:
            holder = Holder(int(entity_id), str(kind), external_ref)
            if holder not in holders.setdefault(norm, []):
                holders[norm].append(holder)
    loaded: set[tuple[str, str]] = set()
    for chunk in _chunks(sorted(refs), _SNAPSHOT_CHUNK):
        result = await session.execute(
            select(Entity.kind, Entity.external_ref).where(
                Entity.external_ref.in_(chunk)
            )
        )
        for kind, external_ref in result:
            loaded.add((str(kind), str(external_ref)))
    if refs:
        # A promoted row no longer holds the ref the file knows it by: the ref
        # moved to ``former_refs``. It is still the same entity, already loaded.
        result = await session.execute(
            select(Entity.kind, Entity.entity_metadata["former_refs"]).where(
                Entity.entity_metadata.has_key("former_refs")  # noqa: W601 (JSONB ?)
            )
        )
        for kind, former in result:
            for ref in former or []:
                if isinstance(ref, str) and ref in refs:
                    loaded.add((str(kind), ref))
    return holders, loaded


async def _unnamed_entities(
    session: AsyncSession,
) -> dict[tuple[str, str], list[Holder]]:
    """The entities ``no_alias`` rows made, by kind and normalised name.

    One small read (a few hundred rows): their only name is ``canonical_name``,
    so the alias look-up in ``_registry_snapshot`` cannot find them.
    """
    out: dict[tuple[str, str], list[Holder]] = {}
    result = await session.execute(
        select(Entity.id, Entity.kind, Entity.external_ref, Entity.canonical_name).where(
            Entity.entity_metadata["no_alias"].astext == "true"
        )
    )
    for entity_id, kind, external_ref, name in result:
        holder = Holder(int(entity_id), str(kind), external_ref)
        out.setdefault((str(kind), normalize_alias(name)), []).append(holder)
    return out


def _entity_insert(batch: list[PlannedEntity], tag: str):
    """One insert for a batch of entities.

    ``ON CONFLICT (kind, external_ref) DO NOTHING`` needs the unique index the
    migration adds (outline step 2). Until that index exists Postgres refuses
    this statement, so a real load cannot run before the migration: by design.
    """
    values = []
    for entity in batch:
        entity_conf = (_OWN_CONFIDENCE if entity.provisional else _PUBLIC_CONFIDENCE)[0]
        values.append(
            {
                "kind": entity.kind,
                "canonical_name": entity.name,
                "sport_key": entity.sport_key,
                "external_ref": entity.ref,
                "confidence": entity_conf,
                "entity_metadata": {**entity.metadata, "loaded_by": tag},
            }
        )
    return (
        pg_insert(Entity)
        .values(values)
        .on_conflict_do_nothing(
            index_elements=[Entity.kind, Entity.external_ref],
            index_where=Entity.external_ref.isnot(None),
        )
        .returning(Entity.id, Entity.kind, Entity.external_ref)
    )


def _alias_insert(
    made: dict[tuple[str, str], int], batch: list[PlannedEntity], tag: str
):
    """One insert for the names of the entities this batch really made."""
    values = []
    for entity in batch:
        entity_id = made.get((entity.kind, entity.ref))
        if entity_id is None:
            continue  # another run made it first: its names are that run's
        _, main_conf, other_conf = (
            _OWN_CONFIDENCE if entity.provisional else _PUBLIC_CONFIDENCE
        )
        for position, name in enumerate(entity.names):
            values.append(
                {
                    "entity_id": entity_id,
                    "alias": name,
                    "alias_norm": normalize_alias(name)[:300],
                    "alias_type": (
                        ALIAS_CANONICAL if position == 0 else ALIAS_COMMON_NAME
                    ),
                    "source": tag,
                    "confidence": main_conf if position == 0 else other_conf,
                }
            )
    if not values:
        return None
    return (
        pg_insert(EntityAlias)
        .values(values)
        .on_conflict_do_nothing(constraint="uq_entity_alias_norm_type_source")
    )


async def _apply_catalog_plan(
    session: AsyncSession, plan: CatalogPlan, tag: str
) -> dict[str, int]:
    """Write a plan: entities, then their names, one commit per batch."""
    stats = {"entities_made": 0, "names_made": 0, "entities_made_by_another_run": 0}
    for batch in _chunks(plan.create, _WRITE_CHUNK):
        result = await session.execute(_entity_insert(batch, tag))
        made = {
            (str(kind), str(ref)): int(entity_id) for entity_id, kind, ref in result
        }
        stats["entities_made"] += len(made)
        stats["entities_made_by_another_run"] += len(batch) - len(made)
        names = _alias_insert(made, batch, tag)
        if names is not None:
            name_result = await session.execute(names)
            stats["names_made"] += int(name_result.rowcount or 0)
        await session.commit()
    return stats


async def seed_from_catalog(
    session: AsyncSession,
    path: str,
    *,
    batch: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Load a catalog file into the registry. Reads and reports by default.

    Each line of the file is one entity::

        {"kind": "person", "name": "Viktor Hovland", "ref": "wikidata:Q56184515",
         "names": ["Viktor Hovland"], "provisional": false}
        {"kind": "person", "name": "Lexi Stephens", "ref": "bl:person:the voice season 30:lexi stephens",
         "provisional": true, "scope": "the voice season 30", "typed_by": "a show-and-season pattern",
         "group": "the voice season 30 | entertainment", "first_markets": [70001]}
        {"kind": "place", "name": "France", "ref": "wikidata:Q142", "no_alias": true}

    The last form makes the entity without a name in ``entity_aliases``, for a
    thing whose only name another kind already holds.

    With ``dry_run=True`` (the default) it reads the registry, plans, and
    returns the plan's counts and what it skipped. Nothing is written. With
    ``dry_run=False`` it writes the plan in batches and commits each.

    Idempotent: a row whose ``(kind, ref)`` is already in the registry is
    skipped, so a second run makes zero. See the section comment above for the
    name guards and the undo tag.
    """
    tag = catalog_tag(batch)
    rows = read_catalog(path)
    norms: set[str] = set()
    refs: set[str] = set()
    for row in rows:
        if _row_problem(row) is None:
            refs.add(row["ref"])
            norms.update(normalize_alias(n) for n in _clean_names(row))
    holders, loaded = await _registry_snapshot(session, norms, refs)
    unnamed = await _unnamed_entities(session)
    plan = plan_catalog_load(rows, holders=holders, loaded_refs=loaded, unnamed=unnamed)
    result: dict[str, Any] = {
        "batch": tag,
        "dry_run": dry_run,
        **plan.summary(),
        # A person rules on these, so the names are in the result itself. Capped:
        # the full list is the planner's, and a caller that wants it plans directly.
        "skipped_sample": plan.skipped[:50],
        "names_dropped_sample": plan.names_dropped[:50],
    }
    if dry_run:
        result["entities_made"] = 0
        result["names_made"] = 0
        return result
    result.update(await _apply_catalog_plan(session, plan, tag))
    return result


async def promote(
    session: AsyncSession,
    entity_id: int,
    public_id: str,
    *,
    batch: str,
    names: Iterable[str] = (),
    dry_run: bool = True,
) -> dict[str, Any]:
    """Give an entity of our own the public id a later look-up found for it.

    The row keeps its id, so every market that points at it stays valid. Its
    old ref and confidence are kept in ``entity_metadata`` (``former_refs``,
    ``former_confidence``) so the promotion can be taken back, ``provisional``
    is cleared, and the public item's ``names`` are added under the same guards
    as a load (a name another entity carries, or a must-not name, is not added;
    a name the entity already carries is left as it is).

    Refused, and nothing written, when the entity is missing, already holds a
    different public id, another row already holds this public id, or the
    entity still has same-name copies in its sport family (the cleanup pass
    keeps the lowest id of those, so it must run first). Joining two rows is a
    separate step (it has to repoint the markets that point at the emptied
    row) and is not done here.

    The old ref stays an anchor: the person seeds and the catalog loader both
    read ``former_refs``, so re-running either after a promotion does not make
    a second row for the same entity.

    Returns the decision; with ``dry_run=True`` (the default) it only decides.
    """
    from sqlalchemy import update

    tag = catalog_tag(batch)
    ref = public_ref(public_id)
    row = (
        await session.execute(
            select(
                Entity.id,
                Entity.kind,
                Entity.external_ref,
                Entity.entity_metadata,
                Entity.confidence,
                Entity.canonical_name,
                Entity.sport_key,
            ).where(Entity.id == entity_id)
        )
    ).first()
    result: dict[str, Any] = {
        "entity_id": int(entity_id),
        "public_ref": ref,
        "dry_run": dry_run,
    }
    if row is None:
        return {**result, "status": "not_found"}
    _, kind, old_ref, metadata, old_confidence, canonical_name, sport_key = row
    metadata = dict(metadata or {})
    if kind not in CATALOG_KINDS:
        return {
            **result,
            "status": "refused",
            "why": f"kind {kind!r} is not promotable",
        }
    if old_ref == ref:
        return {**result, "status": "already_promoted"}
    if old_ref and _PUBLIC_REF.match(old_ref):
        return {**result, "status": "refused", "why": "already holds another public id"}
    holder = (
        await session.execute(
            select(Entity.id).where(Entity.external_ref == ref, Entity.id != entity_id)
        )
    ).scalar_one_or_none()
    if holder is not None:
        return {**result, "status": "conflict", "held_by": int(holder)}
    # ``canonicalize_entities`` folds same-name copies of one sport family into
    # the LOWEST id and deletes the rest. Promoting one of those copies before
    # the fold could put the public id on a row the fold then deletes.
    family = (sport_key or "").lower().split("_", 1)[0]
    copies = sorted(
        int(i)
        for (i,) in await session.execute(
            select(Entity.id).where(
                Entity.kind == kind,
                Entity.canonical_name == canonical_name,
                Entity.id != entity_id,
                func.split_part(func.lower(func.coalesce(Entity.sport_key, "")), "_", 1)
                == family,
            )
        )
    )
    if copies:
        return {
            **result,
            "status": "refused",
            "why": "same-name copies in one sport family: run the cleanup pass first",
            "copies": copies,
        }

    wanted: list[str] = []
    seen: set[str] = set()
    for raw in names:
        norm = normalize_alias(raw) if isinstance(raw, str) else ""
        if norm and norm not in seen:
            seen.add(norm)
            wanted.append(raw.strip()[:300])
    holders, _ = await _registry_snapshot(session, seen, set())
    add: list[str] = []
    dropped: list[dict[str, Any]] = []
    for name in wanted:
        norm = normalize_alias(name)
        if any(h.entity_id == int(entity_id) for h in holders.get(norm, ())):
            continue  # the entity already carries this name
        others = holders.get(norm, ())
        if norm in MUST_NOT_LINK_BY_NAME:
            dropped.append({"name": name, "why": SKIP_MUST_NOT})
        elif any(h.kind != kind for h in others):
            dropped.append({"name": name, "why": SKIP_OTHER_KIND})
        elif others:
            dropped.append({"name": name, "why": SKIP_SAME_KIND})
        else:
            add.append(name)

    former = [r for r in metadata.get("former_refs") or [] if isinstance(r, str)]
    if old_ref and old_ref not in former:
        former.append(old_ref)
    new_metadata = {
        **metadata,
        "provisional": False,
        "former_refs": former,
        "former_confidence": float(old_confidence) if old_confidence is not None else None,
        "promoted_by": tag,
    }
    result.update(
        {
            "status": "would_promote" if dry_run else "promoted",
            "former_ref": old_ref,
            "names_to_add": add,
            "names_dropped": dropped,
        }
    )
    if dry_run:
        return result
    # Core update with the whole JSON value (gotcha #4: no ORM assignment for JSONB).
    await session.execute(
        update(Entity)
        .where(Entity.id == entity_id)
        .values(
            external_ref=ref,
            confidence=_PUBLIC_CONFIDENCE[0],
            entity_metadata=new_metadata,
        )
    )
    added = 0
    for name in add:
        if await add_alias(
            session,
            int(entity_id),
            name,
            ALIAS_COMMON_NAME,
            source=tag,
            confidence=_PUBLIC_CONFIDENCE[2],
        ):
            added += 1
    result["names_added"] = added
    await session.commit()
    return result


async def remove_catalog_batch(
    session: AsyncSession, *, batch: str, dry_run: bool = True
) -> dict[str, Any]:
    """Take one batch back: what it loaded, the names it added, what it promoted.

    * entities whose ``entity_metadata.loaded_by`` is the batch's tag are
      deleted (their names go with them);
    * names with ``source`` equal to the tag on entities the batch did NOT make
      (added by ``promote``) are deleted;
    * entities the batch promoted get their former ref and confidence back and
      are marked provisional again, unless another row holds that ref by now:
      those stay promoted and are listed under ``promotions_not_restored``.

    Counts only, unless ``dry_run=False``.
    """
    from sqlalchemy import delete, update

    tag = catalog_tag(batch)
    loaded_by = Entity.entity_metadata["loaded_by"].astext
    promoted_by = Entity.entity_metadata["promoted_by"].astext
    loaded_ids = [
        int(i)
        for (i,) in await session.execute(select(Entity.id).where(loaded_by == tag))
    ]
    promoted = [
        (int(i), dict(md or {}))
        for i, md in await session.execute(
            select(Entity.id, Entity.entity_metadata).where(promoted_by == tag)
        )
        if int(i) not in set(loaded_ids)
    ]
    stray_names = int(
        (
            await session.execute(
                select(func.count())
                .select_from(EntityAlias)
                .where(
                    EntityAlias.source == tag,
                    EntityAlias.entity_id.notin_(loaded_ids or [0]),
                )
            )
        ).scalar_one()
    )
    # A promotion is put back only when its former ref is free: a row that took
    # the ref meanwhile would collide on the unique index and stop the whole undo.
    restorable: list[tuple[int, dict[str, Any]]] = []
    not_restored: list[dict[str, Any]] = []
    for entity_id, metadata in promoted:
        former = [r for r in metadata.get("former_refs") or [] if isinstance(r, str)]
        taken_by = None
        if former:
            taken_by = (
                await session.execute(
                    select(Entity.id).where(
                        Entity.external_ref == former[-1], Entity.id != entity_id
                    )
                )
            ).scalar_one_or_none()
        if taken_by is None:
            restorable.append((entity_id, metadata))
        else:
            not_restored.append(
                {"entity_id": entity_id, "former_ref": former[-1], "held_by": int(taken_by)}
            )
    result: dict[str, Any] = {
        "batch": tag,
        "dry_run": dry_run,
        "entities_loaded_by_batch": len(loaded_ids),
        "names_added_to_other_entities": stray_names,
        "promotions_by_batch": len(promoted),
        "promotions_not_restored": not_restored,
    }
    if dry_run:
        return result
    for entity_id, metadata in restorable:
        former = [r for r in metadata.get("former_refs") or [] if isinstance(r, str)]
        restored = former.pop() if former else None
        metadata.pop("promoted_by", None)
        confidence = metadata.pop("former_confidence", None)
        metadata["former_refs"] = former
        if restored and restored.startswith("bl:"):
            metadata["provisional"] = True
        else:
            # a seeded row never carried the mark before it was promoted
            metadata.pop("provisional", None)
        await session.execute(
            update(Entity)
            .where(Entity.id == entity_id)
            .values(
                external_ref=restored,
                confidence=_OWN_CONFIDENCE[0] if confidence is None else confidence,
                entity_metadata=metadata,
            )
        )
    await session.execute(
        delete(EntityAlias).where(
            EntityAlias.source == tag, EntityAlias.entity_id.notin_(loaded_ids or [0])
        )
    )
    for chunk in _chunks(loaded_ids, _SNAPSHOT_CHUNK):
        await session.execute(delete(Entity).where(Entity.id.in_(chunk)))
    await session.commit()
    result["removed"] = True
    return result


# ---------------------------------------------------------------------------
# Joining a catalog copy into the older row of the same thing (#13903)
# ---------------------------------------------------------------------------
#
# A catalog load makes a row for a public item under the item's own name, and it never loads a
# name an entity already carries. So when the registry already held the thing under the name
# people type, the load made a second row beside it: "Manchester City F.C." (the public id, and
# every market tie) beside the older "Manchester City" (the name a search is typed in). A typed
# name then leads to a row with no ties.
#
# ``join_catalog_copy`` joins one such pair. The OLDER row stays, with its id. It takes the
# public id and the copy's names; the copy goes. Market ties are held by entity id on the
# markets, so the link file is run once more afterwards (``backfill_entity_links``): its refs
# now lead to the older row, and each tie follows. Nothing else stores an entity id.
#
# WHAT IT REFUSES. A pair is joined only as it was graded: both ids, both names, the kind and
# the public id are stated in the pair and compared with the rows. It refuses a copy no catalog
# load made, a keeper a catalog load made, a keeper that already holds a public id, a copy that
# bridges to a team row or has taken copies in itself, and any join that would lose a name
# (one another entity also carries). A keeper with same-name copies in its sport family WAITS:
# the cleanup pass keeps the lowest id of those and has to run first.
#
# UNDO. What the copy was is written on the keeper (``entity_metadata.joined_copies``) under the
# batch's tag before the copy is deleted. ``undo_catalog_join`` gives the keeper its former ref
# back, removes the names the join added and makes each copy again under its OWN id, so running
# the link file once more puts every tie back where it was.
#
# Dry run is the default. Nothing here is scheduled or exposed by a route.
JOINED_KEY = "joined_copies"
JOIN_PAIR_FIELDS = ("keep_id", "copy_id", "ref", "kind", "keep_name", "copy_name")

JOIN_WOULD = "would_join"
JOIN_DONE = "joined"
JOIN_ALREADY = "already_joined"
JOIN_WAITS = "waits"
JOIN_REFUSED = "refused"
JOIN_NOT_FOUND = "not_found"

_ENTITY_COLUMNS = (
    "id",
    "kind",
    "canonical_name",
    "slug",
    "sport_id",
    "sport_key",
    "source_team_id",
    "date_window_start",
    "date_window_end",
    "external_ref",
    "entity_metadata",
    "confidence",
    "created_at",
)


def _join_pair_problem(pair: Any) -> Optional[str]:
    """Why this pair cannot be read, or None. Pure."""
    if not isinstance(pair, dict):
        return "a pair is an object"
    for key in ("keep_id", "copy_id"):
        value = pair.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            return f"{key} is a positive whole number"
    if pair["keep_id"] == pair["copy_id"]:
        return "a row is not joined into itself"
    for key in ("ref", "kind", "keep_name", "copy_name"):
        if not isinstance(pair.get(key), str) or not pair[key].strip():
            return f"{key} is missing"
    if not _PUBLIC_REF.match(pair["ref"]):
        return "ref is a public id, e.g. 'wikidata:Q42'"
    if pair["kind"] not in CATALOG_KINDS:
        return f"kind {pair['kind']!r} is not a registry kind"
    return None


def _plain(value: Any) -> Any:
    """A column value as JSON can hold it."""
    if value is None or isinstance(value, (bool, int, str, dict, list)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return float(value)


async def _whole_entity(session: AsyncSession, entity_id: int) -> Optional[dict[str, Any]]:
    """One entity and its names as plain values: enough to make the row again."""
    row = (
        await session.execute(
            select(*(getattr(Entity, name) for name in _ENTITY_COLUMNS)).where(
                Entity.id == entity_id
            )
        )
    ).first()
    if row is None:
        return None
    entity = {name: _plain(value) for name, value in zip(_ENTITY_COLUMNS, row)}
    names = [
        {
            "alias": alias,
            "alias_type": alias_type,
            "source": source,
            "confidence": _plain(confidence),
        }
        for alias, alias_type, source, confidence in await session.execute(
            select(
                EntityAlias.alias,
                EntityAlias.alias_type,
                EntityAlias.source,
                EntityAlias.confidence,
            )
            .where(EntityAlias.entity_id == entity_id)
            .order_by(EntityAlias.id)
        )
    ]
    return {"entity": entity, "names": names}


def _join_refusal(
    pair: dict[str, Any], keep: dict[str, Any], copy: dict[str, Any]
) -> Optional[str]:
    """Why these two rows are not the pair that was graded, or may not be joined. Pure."""
    kept, gone = keep["entity"], copy["entity"]
    kept_notes = kept["entity_metadata"] if isinstance(kept["entity_metadata"], dict) else {}
    gone_notes = gone["entity_metadata"] if isinstance(gone["entity_metadata"], dict) else {}
    if kept["kind"] != pair["kind"] or gone["kind"] != pair["kind"]:
        return "the two rows are not both of the kind that was graded"
    if kept["canonical_name"] != pair["keep_name"] or gone["canonical_name"] != pair["copy_name"]:
        return "a row's name is not the name that was graded"
    if gone["external_ref"] != pair["ref"]:
        return "the copy does not hold the public id that was graded"
    if not str(gone_notes.get("loaded_by") or "").startswith(f"{CATALOG_TAG_PREFIX}:"):
        return "only a copy a catalog load made is joined away"
    if kept_notes.get("loaded_by"):
        return "the row that stays is the older one, not one a catalog load made"
    if gone["source_team_id"] is not None:
        return "the copy bridges to a team row"
    if gone_notes.get(JOINED_KEY):
        return "the copy has taken copies in itself: join those back first"
    return None


async def join_catalog_copy(
    session: AsyncSession,
    pair: dict[str, Any],
    *,
    batch: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Join one catalog copy into the older row of the same thing. Dry run unless told otherwise.

    ``pair`` states what was graded: ``keep_id``, ``copy_id``, ``ref`` (the public id the copy
    holds), ``kind``, ``keep_name`` and ``copy_name``. Returns the decision. A dry run asks the
    same question of the same code a real run does (the copy is deleted inside a savepoint,
    ``promote`` is asked, the savepoint is rolled back) and writes nothing.
    """
    from sqlalchemy import delete, update

    tag = catalog_tag(batch)
    problem = _join_pair_problem(pair)
    if problem:
        return {"status": JOIN_REFUSED, "why": problem, "dry_run": dry_run}
    keep_id, copy_id, ref = int(pair["keep_id"]), int(pair["copy_id"]), pair["ref"]
    result: dict[str, Any] = {"keep_id": keep_id, "copy_id": copy_id, "dry_run": dry_run}
    keep = await _whole_entity(session, keep_id)
    copy = await _whole_entity(session, copy_id)
    if keep is None:
        return {**result, "status": JOIN_NOT_FOUND, "why": "the row that stays is not there"}
    if copy is None:
        notes = keep["entity"]["entity_metadata"] or {}
        taken = any(
            isinstance(record, dict) and (record.get("entity") or {}).get("id") == copy_id
            for record in notes.get(JOINED_KEY) or []
        )
        if taken and keep["entity"]["external_ref"] == ref:
            return {**result, "status": JOIN_ALREADY}
        return {**result, "status": JOIN_NOT_FOUND, "why": "the copy is not there"}
    refusal = _join_refusal(pair, keep, copy)
    if refusal:
        return {**result, "status": JOIN_REFUSED, "why": refusal}
    names = [name["alias"] for name in copy["names"]]

    # Ask ``promote`` with the copy out of the way, and take that back.
    trial = await session.begin_nested()
    try:
        await session.execute(delete(Entity).where(Entity.id == copy_id))
        asked = await promote(session, keep_id, ref, batch=batch, names=names)
    finally:
        await trial.rollback()
    if asked["status"] != "would_promote":
        waits = bool(asked.get("copies"))
        return {
            **result,
            "status": JOIN_WAITS if waits else JOIN_REFUSED,
            "why": asked.get("why") or f"promote says {asked['status']}",
            **({"copies": asked["copies"]} if waits else {}),
        }
    if asked["names_dropped"]:
        return {
            **result,
            "status": JOIN_REFUSED,
            "why": "a name of the copy would be lost: another entity carries it too",
            "names_dropped": asked["names_dropped"],
        }
    result.update({"names_to_add": asked["names_to_add"], "former_ref": asked["former_ref"]})
    if dry_run:
        return {**result, "status": JOIN_WOULD}

    notes = dict(keep["entity"]["entity_metadata"] or {})
    records = [r for r in notes.get(JOINED_KEY) or [] if isinstance(r, dict)]
    notes[JOINED_KEY] = [*records, {"batch": tag, **copy}]
    # Core update with the whole JSON value (gotcha #4: no ORM assignment for JSONB).
    await session.execute(update(Entity).where(Entity.id == keep_id).values(entity_metadata=notes))
    await session.execute(delete(Entity).where(Entity.id == copy_id))
    done = await promote(session, keep_id, ref, batch=batch, names=names, dry_run=False)
    if done["status"] != "promoted":
        # ``promote`` commits only when it promotes; a refusal has written nothing, so the
        # note on the keeper and the delete go back with this.
        await session.rollback()
        return {
            **result,
            "status": JOIN_REFUSED,
            "why": done.get("why") or f"promote says {done['status']}",
        }
    return {
        **result,
        "status": JOIN_DONE,
        "names_added": done["names_added"],
        "names_dropped": done["names_dropped"],
    }


async def join_catalog_copies(
    session: AsyncSession,
    pairs: Iterable[Any],
    *,
    batch: str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Join every pair of a graded list, one transaction each. Counts by outcome, and every
    pair that was not joined with the reason."""
    by_status: dict[str, int] = {}
    not_joined: list[dict[str, Any]] = []
    names = 0
    read = 0
    for pair in pairs:
        read += 1
        one = await join_catalog_copy(session, pair, batch=batch, dry_run=dry_run)
        by_status[one["status"]] = by_status.get(one["status"], 0) + 1
        if one["status"] in (JOIN_WOULD, JOIN_DONE):
            names += len(one["names_to_add"])
        elif one["status"] != JOIN_ALREADY:
            not_joined.append(one)
    return {
        "batch": catalog_tag(batch),
        "dry_run": dry_run,
        "pairs_read": read,
        "pairs_by_outcome": dict(sorted(by_status.items())),
        "names_that_move": names,
        "not_joined": not_joined,
    }


def _joined_records(metadata: Any, tag: str) -> list[dict[str, Any]]:
    """The copies this batch joined into one keeper, as they were recorded. Pure."""
    records = (metadata or {}).get(JOINED_KEY) if isinstance(metadata, dict) else None
    return [
        record
        for record in records or []
        if isinstance(record, dict)
        and record.get("batch") == tag
        and isinstance(record.get("entity"), dict)
        and isinstance(record["entity"].get("id"), int)
    ]


async def undo_catalog_join(
    session: AsyncSession, *, batch: str, dry_run: bool = True
) -> dict[str, Any]:
    """Take one join batch back: every keeper as it was, every copy made again under its own id.

    ``remove_catalog_batch`` gives each keeper its former ref and confidence back and removes
    the names the join added. Then each copy is made again from what was written on its keeper:
    the same id, ref, fields and names. A copy whose id or public id is in use by now is left
    out and listed; running this again finishes a run that stopped half way. Run the link file
    once more afterwards, as after the join. Counts only, unless ``dry_run=False``.
    """
    from datetime import date, datetime

    from sqlalchemy import update

    tag = catalog_tag(batch)

    async def keepers() -> list[tuple[int, dict[str, Any]]]:
        rows = await session.execute(
            select(Entity.id, Entity.entity_metadata).where(
                Entity.entity_metadata.has_key(JOINED_KEY)  # noqa: W601 (JSONB ?)
            )
        )
        return [(int(i), dict(md)) for i, md in rows if _joined_records(md, tag)]

    held = await keepers()
    copies = sum(len(_joined_records(md, tag)) for _, md in held)
    result: dict[str, Any] = {
        "batch": tag,
        "dry_run": dry_run,
        "keepers": len(held),
        "copies_to_make_again": copies,
    }
    removal = await remove_catalog_batch(session, batch=batch, dry_run=dry_run)
    result["promotions_by_batch"] = removal["promotions_by_batch"]
    result["names_the_join_added"] = removal["names_added_to_other_entities"]
    result["promotions_not_restored"] = removal["promotions_not_restored"]
    if dry_run:
        return result

    made = 0
    left_out: list[dict[str, Any]] = []
    for keep_id, metadata in await keepers():
        mine = _joined_records(metadata, tag)
        remaining = [r for r in metadata.get(JOINED_KEY) or [] if r not in mine]
        for record in mine:
            entity = record["entity"]
            clash = (
                await session.execute(
                    select(Entity.id).where(
                        (Entity.id == entity["id"])
                        | (
                            (Entity.kind == entity["kind"])
                            & (Entity.external_ref == entity["external_ref"])
                        )
                    )
                )
            ).scalars().first()
            if clash is not None:
                remaining.append(record)
                left_out.append(
                    {"copy_id": entity["id"], "keep_id": keep_id, "in_the_way": int(clash)}
                )
                continue
            values = dict(entity)
            for key in ("date_window_start", "date_window_end"):
                if values.get(key):
                    values[key] = date.fromisoformat(values[key])
            if values.get("created_at"):
                values["created_at"] = datetime.fromisoformat(values["created_at"])
            else:
                values.pop("created_at", None)
            await session.execute(pg_insert(Entity).values(**values))
            for name in record.get("names") or []:
                norm = normalize_alias(name["alias"])
                await session.execute(
                    pg_insert(EntityAlias).values(
                        entity_id=entity["id"],
                        alias=name["alias"],
                        alias_norm=norm[:300],
                        alias_type=name["alias_type"],
                        source=name["source"],
                        confidence=name["confidence"],
                    )
                )
            made += 1
        notes = dict(metadata)
        if remaining:
            notes[JOINED_KEY] = remaining
        else:
            notes.pop(JOINED_KEY, None)
        await session.execute(
            update(Entity).where(Entity.id == keep_id).values(entity_metadata=notes or None)
        )
    await session.commit()
    result.update({"copies_made_again": made, "copies_left_out": left_out})
    return result
