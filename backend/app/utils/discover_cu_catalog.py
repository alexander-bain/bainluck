"""Read CU comparisons in bounded batches. No writes or enrichment calls."""

from sqlalchemy import or_, select

from app.models.models import Entity, FuturesMarket, FuturesOutcome, Team
from app.utils.cu_frame import sanitize_cu_frame
from app.utils.discover_comparison_inputs import instant
from app.utils.discover_cu_machinery import build_cu_comparisons
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import (
    BOOK_REFUSED_KEY,
    ENTITY_LINKS_METADATA_KEY,
    MARKET_SHAPE_METADATA_KEY,
    VENUE_SETTLED_KEY,
)

_FIELD_SHAPE = ("exhaustive", "expected_winners", "outcome_relation", "outcome_count")
_MAX_MARKETS = 4096
_MAX_ROWS = 24000
_MAX_SIBLINGS = 32768


def _shape_columns(meta):
    # Keep JSON booleans intact in both PostgreSQL and offline SQLite replays.
    # SQLite's JSON_EXTRACT turns true into 1, which cannot prove exclusivity.
    shape = meta[MARKET_SHAPE_METADATA_KEY]
    return [shape.op("->")(k).label("shape_" + k) for k in _FIELD_SHAPE]


def refresh_cu_window(market):
    """Re-read an explicitly blank v2 window on a copy, before sibling discovery.

    A settlement can disambiguate a literal in the title. It cannot supply a
    missing date, clear a different refusal, or replace an existing window.
    """
    meta = market["market_metadata"]
    profile = meta.get(DISCOVER_LLM_METADATA_KEY)
    if (
        not isinstance(profile, dict)
        or profile.get("schema_version") != 2
        or profile.get("frame_drop_reason")
        or profile.get("frame_slot_drops") not in (None, {}, {"window_date": "invalid_window_date"})
    ):
        return market
    old = profile.get("frame")
    if not isinstance(old, dict) or "window_date" not in old or old["window_date"] is not None:
        return market
    stamp = instant(market.get("resolution_date"))
    if not stamp or not isinstance(market.get("name"), str):
        return market
    drops = {}
    frame, reason = sanitize_cu_frame(
        old, title=market["name"], settles_on=stamp.date(), slot_drops=drops
    )
    if not frame or reason or drops:
        return market
    window = frame["window_date"]
    if not window or window.startswith("--"):
        return market
    updated = {**profile, "frame": frame, "frame_slot_drops": {}}
    return {**market, "market_metadata": {**meta, DISCOVER_LLM_METADATA_KEY: updated}}


async def read_cu_catalog(db, now):
    # Do not fetch unrelated metadata, scan the unfiltered outcome table or truncate a book.
    market = FuturesMarket
    meta = market.market_metadata
    profile = meta[DISCOVER_LLM_METADATA_KEY]
    legacy = meta["cu_profile"]
    query = (
        select(
            market.id,
            market.source,
            market.external_id,
            market.name,
            market.category,
            market.llm_sport_category,
            market.group_id,
            market.market_type,
            market.mutually_exclusive,
            market.status,
            market.resolution_date,
            market.expiration_time,
            meta[ENTITY_LINKS_METADATA_KEY].label("links"),
            profile.label("profile"),
            legacy.label("alternate"),
            *_shape_columns(meta),
        )
        .where(
            market.source.in_(("kalshi", "polymarket")),
            market.status == "open",
            market.event_id.is_(None),
            market.settled_at.is_(None),
            market.resolution_date > now,
            or_(market.expiration_time.is_(None), market.expiration_time > now),
            meta[VENUE_SETTLED_KEY].astext.is_(None),
            meta[BOOK_REFUSED_KEY].astext.is_(None),
            meta[ENTITY_LINKS_METADATA_KEY].astext.is_not(None),
            or_(profile["frame"].astext.is_not(None), legacy["frame"].astext.is_not(None)),
        )
        .limit(_MAX_MARKETS + 1)
    )
    result = (await db.execute(query)).mappings().all()
    if not result or len(result) > _MAX_MARKETS:
        return None
    parents = {}
    ids = set()
    for row in result:
        m = dict(row)
        links = m.pop("links")
        profile = m.pop("profile")
        alternate = m.pop("alternate")
        m["market_metadata"] = {
            DISCOVER_LLM_METADATA_KEY: profile if profile is not None else alternate,
            ENTITY_LINKS_METADATA_KEY: links,
            MARKET_SHAPE_METADATA_KEY: {k: m.pop("shape_" + k, None) for k in _FIELD_SHAPE},
        }
        m["outcomes"] = []
        parents[m["id"]] = refresh_cu_window(m)
        if isinstance(links, dict):
            for slot in ("title", "options"):
                if isinstance(links.get(slot), list):
                    ids.update(i for i in links[slot] if type(i) is int and 0 < i <= 2147483647)
    if not ids or len(ids) > _MAX_ROWS:
        return None
    leg = FuturesOutcome
    query = (
        select(
            leg.id,
            leg.external_id,
            leg.market_id,
            leg.team_id,
            leg.name,
            leg.current_probability,
            leg.current_yes_bid,
            leg.current_yes_ask,
            leg.last_updated,
            leg.is_winner,
            leg.resolution_source,
        )
        .where(leg.market_id.in_(parents.keys()))
        .limit(_MAX_ROWS + 1)
    )
    outcomes = (await db.execute(query)).mappings().all()
    if len(outcomes) > _MAX_ROWS:
        return None
    for row in outcomes:
        parents[row["market_id"]]["outcomes"].append(dict(row))
    query = (
        select(
            Entity.id,
            Entity.kind,
            Entity.canonical_name,
            Entity.slug,
            Entity.sport_key,
            Entity.source_team_id,
            Entity.external_ref,
            Team.id.label("team_id"),
            Team.logo_url_large,
            Team.logo_url,
        )
        .select_from(Entity)
        .outerjoin(Team, Entity.source_team_id == Team.id)
        .where(Entity.id.in_(ids))
    )
    entities = {}
    teams = {}
    for row in (await db.execute(query)).mappings():
        entities[row["id"]] = dict(row)
        if row["team_id"] is not None:
            teams[row["team_id"]] = dict(
                id=row["team_id"], logo_url_large=row["logo_url_large"], logo_url=row["logo_url"]
            )
    # The projection above deliberately excludes incomplete parents. Never
    # let that narrow an otherwise displayable curve. Fetch only the labels
    # needed to veto an incomplete group, never their outcomes or metadata.
    sources = set()
    for m in parents.values():
        profile = m["market_metadata"][DISCOVER_LLM_METADATA_KEY]
        frame = profile.get("frame") if isinstance(profile, dict) else None
        if isinstance(frame, dict) and frame.get("window_date"):
            sources.add(m["source"])
    excluded = []
    if sources:
        query = (
            select(market.source, market.name, market.group_id, market.status)
            .where(
                market.source.in_(sources),
                market.status == "open",
                market.event_id.is_(None),
                market.id.not_in(parents.keys()),
            )
            .limit(_MAX_SIBLINGS + 1)
        )
        excluded = (await db.execute(query)).mappings().all()
        if len(excluded) > _MAX_SIBLINGS:
            return None
    return list(parents.values()), entities, teams, excluded


def cu_additions(catalog, cards, now):
    reserved = {
        mid
        for card in cards
        for mid in (card.get("market_ids") or [r["market_id"] for r in card["rows"]])
    }
    parents, entities, teams, excluded = catalog
    return build_cu_comparisons(
        parents, entities, teams, as_of=now, reserved_market_ids=reserved, excluded_parents=excluded
    ).cards
