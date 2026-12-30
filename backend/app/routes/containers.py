"""`GET /api/containers/{slug}` — one container, its members, by section.

#2927 Phase 4. The generic read path the hub flips to once container output
covers what the register renders (spec §5 M4). Until then it is behind
``CONTAINERS_READ_ENABLED`` and serves 404, so the route can ship, be exercised
and be measured without any user reaching a half-assembled hub.

THE HUB READS SECTIONS; IT DOES NOT CLASSIFY. Every member arrives with the
class that was computed once at assembly and stored on its edge (doctrine
§C.4). Three consumers re-deriving a class is how six sections become four in
one place and eight in another, so this route does no classification at all —
it groups by a column.

`unclassified` IS RETURNED, ALWAYS, AND LAST. A member we could not classify is
a member we would otherwise silently lose, which is the failure this program
exists to end. It is never filtered out here and never folded into another
section; it gets the last slot so a hub can render it as a trailing group or a
count without deciding to hide it.

WHY THE FLAG DEFAULTS TO OFF. A container that has not been assembled yet
returns an honest 404 rather than an empty hub. An empty section list rendered
as a page is indistinguishable, from outside, from a tournament with nothing
on — and #2215's empty-card lesson is that the fail-closed direction is the
only safe one.

#9636 — A READER SEES ONLY A PUBLISHED COLLECTION, AS CARDS IT ALREADY KNOWS.
Membership now comes from ``read_published`` (#9651), which returns the
revision and the members from ONE statement, so a payload can never pair
revision N with revision N+1's members. The route never re-reads membership.
Only ``published`` carries members; ``unpublished`` (the default, and every
state this code has not heard of), ``withdrawn`` and ``empty`` are explicit 200
states with no members, and a slug with no collection is a 404 that names its
state. Every member is then batch-hydrated through the serializers the events
list and search already serve (a constant number of queries, however many
members), and a member whose row is gone is WITHHELD WITH A REASON — never a
card we invented and never a link to a page that does not exist. The pure half
lives in ``app.utils.container_presentation``.

#9982 — THE PUBLISHED READ IS LIVE; THE CARDS BEHIND IT ARE CACHED. Week 4's
3,479 members took ~5 s to hydrate on every request. The published read still
runs every time and names the revision; the hydrated, rendered body is cached
per (slug, revision) and ages on the Discover feed's clock — see
``app.utils.container_read_cache`` and the section at the end of this file.
``CONTAINERS_READ_CACHE_ENABLED=false`` is the kill switch.

#9935 — A THEME COLLECTION IS READ FROM ITS SNAPSHOT, A PAGE AT A TIME. Oscars
2027 and AI are assembled by ``app.tasks.theme_assembly``, which publishes one
immutable snapshot per (container, revision): the shown ids in page order, the
withheld ids by reason and the counts. A theme slug reads the snapshot at the
LIVE ``membership_revision`` (the published read names it), pages it with an
opaque ``(class rank, id)`` cursor, and hydrates only that page through the
same card serializer. The counts come from the snapshot, so they are the same
on every page. A ``revision`` other than the live one answers page 1 of the
live revision with ``revision_moved: true`` — never a mix of two revisions. No
snapshot at the live revision answers the existing 503 "building". Every other
slug is served exactly as before, whatever ``revision``/``cursor``/``limit``
say.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import bisect
import json
import logging
import math
import os
import time
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import wraps
from time import perf_counter
from typing import Annotated, Any, Awaitable, Callable, Iterator, Literal, Optional, ParamSpec, TypeVar
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.services import get_db
from app.utils import event_relations
from app.services.midterms_collection import load_midterms_cards
from app.utils.midterms_collection import MANIFEST, MARKET_IDS, SECTION_CLASSES, SLUG as MIDTERMS_SLUG, midterms_children, midterms_pin, present_midterms_sections
from app.utils.container_corrections import (
    READ_EMPTY,
    READ_PUBLISHED,
    READ_UNAVAILABLE,
    read_published,
)
from app.utils.container_graph import CLASS_UNCLASSIFIED, EDGE_CLASSES
from app.utils.container_nfl_leaders_cache import (
    WeekLeaders,
    decode_week_leaders,
    unavailable_week_leaders,
    week_game_ids,
    week_leaders_key,
    week_prop_leaders_licensed,
)
from app.utils.container_presentation import (
    EDITION_NFL_WEEK,
    MEMBER_EVENT,
    MEMBER_MARKET,
    WITHHELD_UNSERIALIZABLE,
    container_destination,
    edition_for_slug,
    present_sections,
)
from app.utils.container_read_cache import (
    CachedRead,
    container_read_cache_enabled,
    container_read_cache_key,
    decode_entry,
    encode_entry,
    payload_deadlines,
)
from app.utils.container_week_preview import (
    MarketSummary, PAGE_DEFAULT, PAGE_MAX, PREVIEW_LIMIT, PreparedWeekMarketPreview,
    WeekMarketPreview,
    decode_prepared_week_preview,
    decode_cursor as decode_week_cursor,
    encode_cursor as encode_week_cursor,
    market_member_classes, plan_market_preview, prepared_week_preview_key, presented_members,
)

logger = logging.getLogger(__name__)

# #12337: public timings identify the remaining cold-read delay without SQL,
# parameters or an admin/database request. Nested/concurrent stages overlap;
# their durations must not be added together.
_stage_timings: ContextVar[Optional[dict[str, float]]] = ContextVar(
    "container_stage_timings", default=None
)
# The worker calls the builder directly and must finish its cache writes
# before its event loop closes. The HTTP reader's loop stays alive.
_container_http_read: ContextVar[bool] = ContextVar("container_http_read", default=False)
_P = ParamSpec("_P")
_T = TypeVar("_T")


@contextmanager
def _time_stage(name: str) -> Iterator[None]:
    timings = _stage_timings.get()
    if timings is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        timings[name] = timings.get(name, 0.0) + (perf_counter() - started) * 1000


def _timed_read(name: str) -> Callable[[Callable[_P, Awaitable[_T]]], Callable[_P, Awaitable[_T]]]:
    def decorate(function: Callable[_P, Awaitable[_T]]) -> Callable[_P, Awaitable[_T]]:
        @wraps(function)
        async def measured(*args: _P.args, **kwargs: _P.kwargs) -> _T:
            with _time_stage(name):
                return await function(*args, **kwargs)
        return measured
    return decorate


router = APIRouter(tags=["Containers"])


def containers_read_enabled() -> bool:
    """Read at call time, not at import.

    A module-level constant would freeze the flag at dyno boot, so turning the
    hub on would need a restart — and a flag you have to restart to flip is a
    flag nobody flips during an incident.
    """
    return os.getenv("CONTAINERS_READ_ENABLED", "false").lower() == "true"


def midterms_enabled() -> bool:
    from app.tasks.container_assembly import collections_enabled
    return os.getenv("COLLECTIONS_ENABLED", "false").lower() == "true" and collections_enabled()


#: The order sections are rendered in. Explicit rather than alphabetical: the
#: hub's first screen should be the draw, not the props.
#:
#: `unclassified` is pinned LAST by construction below rather than by sitting
#: last in this tuple, so a future edit that reorders these cannot accidentally
#: promote it above a real section.
CLASS_ORDER = (
    "match_winner",
    "doubles",
    "advancement",
    "title",
    "prop",
    "side_question",
    "departure_announced",
    "departure_vacated",
    "departure_rules_unread",
    "departure_left_administration",
    "after_role",
)


def order_classes(present: set) -> list:
    """Named sections in policy order, then anything new, then unclassified.

    The middle term matters: a class added to the vocabulary and not to
    ``CLASS_ORDER`` still renders, at the end but before `unclassified`. The
    alternative — dropping it — would make adding a class a silent way to hide
    a whole section, which is the same failure as dropping a member.
    """
    ordered = [c for c in CLASS_ORDER if c in present]
    extras = sorted(present - set(CLASS_ORDER) - {CLASS_UNCLASSIFIED})
    tail = [CLASS_UNCLASSIFIED] if CLASS_UNCLASSIFIED in present else []
    return ordered + extras + tail


@_timed_read("references")
async def _load_event_card_references(db: AsyncSession, names: list[str]) -> tuple[dict, dict]:
    from app.routes.events import _build_team_lookup, _load_gei_percentiles

    with _time_stage("percentiles"):
        percentiles = await _load_gei_percentiles(db)
    with _time_stage("teams"):
        teams = await _build_team_lookup(db, names)
    return percentiles, teams


async def _read_event_card_references(names: list[str]) -> tuple[dict, dict]:
    """Read the canonical EI/team references on one separate session."""
    from app.services.database import async_session_maker

    async with async_session_maker() as reference_db:
        return await _load_event_card_references(reference_db, names)


@_timed_read("event_cards")
async def _hydrate_event_cards(
    db: AsyncSession, event_ids: list, *, compact: bool = False,
    concurrent_references: bool = True,
) -> tuple[dict, dict]:
    """``({event_id: card}, {("event", id): reason})`` in a constant query count.

    The card uses ``GET /api/events``' canonical data readers and formatter.
    Compact reads overlap EI/team references with the bookmaker/fold reads,
    using a separate session whose lifetime is joined by the task group. The
    page-level duplicate drains of the list are deliberately NOT applied:
    membership was decided by assembly on the authority's ids, and a reader
    route that dropped members would be a second, unaudited membership rule.
    """
    if not event_ids:
        return {}, {}
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload

    from app.models import Event

    with _time_stage("event_rows"):
        events = (
            await db.execute(
                select(Event)
                .options(joinedload(Event.sport))
                .where(Event.id.in_(event_ids))
                .order_by(Event.id)
            )
        ).scalars().all()
    if not events:
        return {}, {}
    if compact and concurrent_references:
        names = sorted(
            {
                name
                for event in events
                for name in (event.home_team_name, event.away_team_name)
                if name
            }
        )
        async with asyncio.TaskGroup() as reads:
            references = reads.create_task(
                _read_event_card_references(names), name="container-card-references"
            )
            return await _assemble_event_cards(db, events, references=references, compact=True)
    return await _assemble_event_cards(db, events, compact=compact)


async def _assemble_event_cards(
    db: AsyncSession, events: list, *, references: Optional[asyncio.Task] = None,
    compact: bool = False,
) -> tuple[dict, dict]:
    from datetime import datetime, timedelta, timezone

    from app.routes.events import (
        _format_event_with_aggregated_odds,
        latest_odds_per_bookmaker_query,
    )
    from app.utils.proven_duplicates import folded_card_numbers_batch
    from app.utils.settled_hero import resolve_settled_hero
    from app.utils.unified_game_read import load_unified_game_reads
    from app.utils.venue_settlement_reader import attach_venue_settlement

    finish_cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    bookmaker_event_ids = [
        event.id for event in events
        if not (
            compact
            and event.completed_at is not None
            and event.completed_at.tzinfo is not None
            and event.completed_at <= finish_cutoff
            and event.opening_home_probability
            and event.opening_away_probability
            and resolve_settled_hero(
                status=event.status, home_score=event.home_score,
                away_score=event.away_score, completed_at=event.completed_at,
            ) is not None
        )
    ]

    async def _timed_fold_cards(sess, evs):
        with _time_stage("folded_numbers"):
            return await folded_card_numbers_batch(sess, evs)

    _unified_cards = await load_unified_game_reads(
        db,
        events,
        collapse_in_page=False,
        include_same_league_external=True,
        include_odds=True,
        odds_event_id_filter=set(bookmaker_event_ids),
        include_live_projections=True,
        include_recent_projections=True,
        fold_card_fn=_timed_fold_cards,
        odds_query_fn=latest_odds_per_bookmaker_query,
        stage_timer_fn=_time_stage,
        fault_tolerant_external=True,
        fault_tolerant_odds=False,
    )
    odds_map = _unified_cards.odds_map
    folded_map = _unified_cards.folded_card_map

    if references is None:
        names = {n for e in events for n in (e.home_team_name, e.away_team_name) if n}
        gei_percentiles, team_lookup = await _load_event_card_references(db, sorted(names))
    else:
        with _time_stage("reference_wait"):
            gei_percentiles, team_lookup = await references

    cards: dict = {}
    failed: dict = {}
    formatted_events = []
    formatted = []
    for e in events:
        folded = folded_map.get(e.id)
        _unified_ev = _unified_cards.by_id.get(e.id)
        # Gotcha #42: one row the serializer cannot draw is withheld with a
        # reason; it never takes the rest of the hub down with it.
        try:
            card = _format_event_with_aggregated_odds(
                e,
                _unified_ev.odds_data if _unified_ev is not None else odds_map.get(e.id),
                gei_percentiles,
                team_lookup=team_lookup,
                folded_sources=(
                    _unified_ev.folded_sources
                    if _unified_ev is not None
                    else (folded.win_probability_sources if folded is not None else None)
                ),
                folded_opening=(
                    _unified_ev.folded_opening
                    if _unified_ev is not None
                    else (folded.opening if folded is not None else None)
                ),
                three_way_books=(
                    _unified_ev.three_way_books if _unified_ev is not None else None
                ),
            )
        except Exception:  # noqa: BLE001 — per-item guard, logged loudly
            logger.exception("container hub: event %s card failed", e.id)
            failed[(MEMBER_EVENT, int(e.id))] = WITHHELD_UNSERIALIZABLE
            continue
        formatted_events.append(e)
        formatted.append(card)
        cards[int(e.id)] = card

    with _time_stage("venue_settlement"):
        await attach_venue_settlement(db, formatted_events, formatted, datetime.now(timezone.utc))
    with _time_stage("pregame"):
        await _attach_settled_prematch(
            db, formatted_events, cards, folded_map,
            defer_missing_cache_writes=compact and _container_http_read.get(),
        )
    return cards, failed


async def _attach_settled_prematch(
    db: AsyncSession, events: list, cards: dict, folded_map: dict, *,
    defer_missing_cache_writes: bool = False,
) -> None:
    """A settled hub card's ``prematch_odds`` — the number its own page prints. #10273.

    The list card this hub reuses carries only ``opening_odds``, the sportsbook
    median. The event page (#8315) and the Discover card serve ``prematch_odds``
    off Alex's ladder (Kalshi → Polymarket → sportsbooks), so a reader tapping a
    finished game on the NFL Week 4 hub watched its number move: Steelers @
    Browns (14780550) printed 59% on the hub and "Pre-match 60%" on its page,
    measured 2026-10-03 03:05Z. The iPhone card already prefers this key.

    NO SECOND LADDER: the same statement (``PREMATCH_PRIOR_SQL``, bound by
    ``prematch_prior_binds`` so only settled, kicked-off rows read), the same
    row shape, the same resolver and the same paired rounding as
    ``events._settled_prematch_odds`` — one read for the whole hub instead of
    one per card. The books rung is the opening line this card already prints
    (the fold's, #5853), through the event route's truthiness test.

    A failed read costs the hub this key and nothing else: it runs in a
    SAVEPOINT, and every card then answers from its books rung alone. The read
    itself is ``utils.settled_prematch_batch``, shared with the team page
    (#10589), so the surfaces cannot drift apart.
    """
    from app.utils.settled_prematch_batch import settled_prematch_odds_by_event

    def _opening(e):
        folded = folded_map.get(e.id)
        if folded is not None:
            return folded.opening
        return (e.opening_home_probability, e.opening_away_probability)

    served = await settled_prematch_odds_by_event(
        db, events, opening=_opening, surface="container hub",
        defer_missing_cache_writes=defer_missing_cache_writes,
    )
    for event_id, prematch_odds in served.items():
        card = cards.get(event_id)
        if card is not None:
            card["prematch_odds"] = prematch_odds


@_timed_read("market_cards")
async def _hydrate_market_cards(
    db: AsyncSession, market_ids: list, *, nfl_week: bool = False
) -> tuple[dict, dict, dict]:
    """``({market_id: card}, {market_id: event_id}, failures)``, constant queries.

    The card is search's futures card (``_format_futures_for_search``) with
    #6993's withheld-price set computed for ALL boards in one pass
    (``withheld_price_outcome_ids_for_markets``, at most four queries), so a hub
    card never prints a price its own page refuses. A board whose withheld set
    could not be computed is served unscreened, exactly as search serves it.
    """
    if not market_ids:
        return {}, {}, {}
    from sqlalchemy import select
    from sqlalchemy.orm import joinedload, selectinload

    from app.models import FuturesMarket
    from app.routes.events import _format_futures_for_search
    from app.routes.futures import withheld_price_outcome_ids_for_markets
    from app.utils.container_game_winner import RELATED_LINK_LIMIT, related_link_presentation
    from app.utils.market_display_name import fill_market_display_name_blank

    with _time_stage("market_rows"):
        markets = (
            await db.execute(
                select(FuturesMarket)
                # The scalar sport can join the market row. Keep outcomes in
                # one separate batch so a long ladder does not repeat that row.
                .options(joinedload(FuturesMarket.sport), selectinload(FuturesMarket.outcomes))
                .where(FuturesMarket.id.in_(market_ids))
                .order_by(FuturesMarket.id)
            )
        ).scalars().all()
    if not markets:
        return {}, {}, {}

    with _time_stage("withheld_prices"):
        withheld = await withheld_price_outcome_ids_for_markets(db, markets)
    cards: dict = {}
    event_ids: dict = {}
    failed: dict = {}
    for m in markets:
        try:
            card = _format_futures_for_search(m, withheld.get(m.id))
            top_outs = card.get("top_outcomes") or ()
            lead_out_name = (
                top_outs[0].get("name")
                if top_outs and isinstance(top_outs[0], dict)
                else None
            )
            card["name"] = fill_market_display_name_blank(
                card.get("name"),
                lead_outcome_name=lead_out_name,
                outcome_count=card.get("outcome_count"),
            )
            if nfl_week:
                card["collection_link_presentation"] = related_link_presentation(
                    m.market_type, m.name, m.external_id
                )
        except Exception:  # noqa: BLE001 — per-item guard (gotcha #42)
            logger.exception("container hub: market %s card failed", m.id)
            failed[(MEMBER_MARKET, int(m.id))] = WITHHELD_UNSERIALIZABLE
            continue
        cards[int(m.id)] = card
        event_ids[int(m.id)] = int(m.event_id) if m.event_id is not None else None
    if nfl_week:
        related_counts = Counter(event_ids.values())
        for market_id, event_id in event_ids.items():
            if related_counts[event_id] > RELATED_LINK_LIMIT:
                cards[market_id].pop("collection_link_presentation", None)
    return cards, event_ids, failed


def _state_payload(published, edition: Optional[dict]) -> dict:
    """The fields every 200 carries, whatever the state."""
    return {
        "state": published.state,
        "slug": published.slug,
        "revision": published.revision,
        "reason": published.reason,
        "edition": edition,
    }


def _container_header(row) -> dict:
    return {
        "id": int(row[0]),
        "kind": row[1],
        "name": row[2],
        "slug": row[3],
        "category": row[4],
        "status": row[5],
        "window_start": row[6].isoformat() if row[6] else None,
        "window_end": row[7].isoformat() if row[7] else None,
        "parent_container_id": int(row[8]) if row[8] is not None else None,
    }


@router.get("/discover")
async def get_discoverable_containers(
    league: Optional[Literal["nfl", "mlb"]] = Query(None),
    season: int = Query(2026, ge=2000, le=2100),
    limit: int = Query(20, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Browse published NFL/MLB hubs using the shared discovery contract."""
    from app.services.container_discovery import discover_collections

    read = await discover_collections(db, league=league, season=season, limit=limit)
    return {"collections": read.collections}


def _live_sets_utc_now() -> Any:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


@router.get("/live-sets")
async def get_live_kept_collections(response: Response) -> Any:
    """Return live owner-kept question-kind collections refilled nightly from Redis."""
    from datetime import datetime, timedelta, timezone
    from fastapi.responses import JSONResponse
    from app.utils.container_cache_keys import CONTAINER_LIVE_COLLECTIONS_REDIS_KEY
    from app.tasks.redis_state import get_redis_client

    max_age = timedelta(hours=26)

    def _no_store_response(status_code: int, status_label: str, *, refilled_at: str | None = None) -> JSONResponse:
        return JSONResponse(
            status_code=status_code,
            content={
                "kit_page_version": 1,
                "status": status_label,
                "refilled_at": refilled_at,
                "count": None,
                "collections": [],
            },
            headers={"Cache-Control": "no-store"},
        )

    try:
        rc = get_redis_client()
        if rc is None:
            return _no_store_response(503, "unavailable")
        raw = rc.get(CONTAINER_LIVE_COLLECTIONS_REDIS_KEY)
        if not raw:
            return _no_store_response(200, "not_available")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return _no_store_response(503, "unavailable")
    except Exception:
        logger.warning("Failed to read live kept collections from Redis", exc_info=True)
        return _no_store_response(503, "unavailable")

    refilled_raw = payload.get("refilled_at")
    if not isinstance(refilled_raw, str) or not refilled_raw.strip():
        return _no_store_response(200, "stale")
    try:
        refilled_dt = datetime.fromisoformat(refilled_raw.replace("Z", "+00:00"))
        if refilled_dt.tzinfo is None:
            refilled_dt = refilled_dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return _no_store_response(200, "stale")

    if _live_sets_utc_now() - refilled_dt > max_age:
        return _no_store_response(200, "stale", refilled_at=refilled_raw)

    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    return payload


@router.get("/sets")
async def get_container_sets(
    response: Response,
    limit: int = Query(24, ge=1, le=50),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Browse published public sets (`machinery-*`) without fetching a Discover feed (496: A)."""
    from app.utils.roundup_containers import list_public_sets

    sets, total_count = await list_public_sets(db, limit=limit, offset=offset)
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    return {"sets": sets, "total_count": total_count}


def _base_empty(slug: str | None = None) -> dict:
    return {
        "container": None,
        "children": [],
        "sections": [],
        "member_count": 0,
        "withheld": [],
        "withheld_count": 0,
        "assembled": False,
        "known_classes": sorted(EDGE_CLASSES if slug == MIDTERMS_SLUG else EDGE_CLASSES - SECTION_CLASSES),
    }


_MAP_PNG_CACHE: dict[str, tuple[float, bytes]] = {}
_MAP_PNG_TTL_S = 300.0


@router.get("/{slug}/map.png")
async def get_container_map_png(
    slug: str = Path(..., min_length=1, max_length=200),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Server-rendered U.S. snow-chance map PNG for map-look groupings (317: B).

    Dynamically shades the 11 White Christmas cities from live snow probabilities
    with zero baked numeric percentages, so readers on both the website and the
    current iPhone build see an up-to-date map with no app change.
    """
    from app.utils.roundup_containers import (
        ROUNDUP_PRODUCERS,
        _load_last_good_roundup_copy,
        ensure_optional_roundup_candidates,
    )
    from app.utils.white_christmas_map import (
        extract_white_christmas_city_probs,
        render_white_christmas_map_png,
    )

    if slug not in ("white-christmas", "machinery-white-christmas"):
        raise HTTPException(status_code=404, detail="Not found")
    canonical_slug = "machinery-white-christmas"

    ensure_optional_roundup_candidates()

    now_mono = time.monotonic()
    cached = _MAP_PNG_CACHE.get(canonical_slug)
    if cached is not None and (now_mono - cached[0]) < _MAP_PNG_TTL_S:
        return Response(
            content=cached[1],
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=300"},
        )

    city_probs: dict[str, float] = {}
    try:
        producer = ROUNDUP_PRODUCERS.get(canonical_slug)
        if producer is not None:
            cached_tuple = await asyncio.wait_for(
                _load_last_good_roundup_copy(producer, db),
                timeout=3.0,
            )
            if cached_tuple is not None:
                _fi, container_payload, _age, _keep = cached_tuple
                sections = (container_payload or {}).get("sections") or ()
                members = [
                    m
                    for sec in sections
                    if isinstance(sec, dict)
                    for m in (sec.get("members") or ())
                ]
                city_probs = extract_white_christmas_city_probs(members)
            if not city_probs:
                res = await asyncio.wait_for(producer.load(db), timeout=5.0)
                if res and res.members:
                    city_probs = extract_white_christmas_city_probs(res.members)
    except Exception:
        logger.warning(
            "white christmas map live probability lookup fell back to neutral",
            exc_info=True,
        )

    png_bytes = render_white_christmas_map_png(city_probs)
    if city_probs:
        _MAP_PNG_CACHE[canonical_slug] = (now_mono, png_bytes)
        cache_control = "public, max-age=300"
    else:
        cache_control = "no-store"
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": cache_control},
    )


_CARD_ART_ASSETS: dict[str, tuple[str, str]] = {
    # Decision 318 (Candidate B): Rawpixel #5906428, CC0 1.0 Public Domain
    # Source: https://www.rawpixel.com/image/5906428/ring-free-public-domain-cc0-photo
    "machinery-who-gets-engaged": ("who_gets_engaged_ring_cc0.jpg", "image/jpeg"),
    # Carol M. Highsmith, Library of Congress (highsm.04919), Public domain ({{PD-Highsmith}})
    # Source: https://commons.wikimedia.org/wiki/File:Aerial_view_of_the_White_House.jpg
    "machinery-2028-presidential": ("presidential_2028_white_house_pd.jpg", "image/jpeg"),
}


@router.get("/{slug}/card-art.jpg")
async def get_container_card_art_jpg(
    slug: str = Path(..., min_length=1, max_length=200),
) -> Response:
    """Serve verified first-party static card art for machinery groupings."""
    from pathlib import Path as FilePath

    asset = _CARD_ART_ASSETS.get(slug) or _CARD_ART_ASSETS.get(f"machinery-{slug}")
    if asset is None:
        raise HTTPException(status_code=404, detail="Not found")
    filename, media_type = asset
    asset_path = FilePath(__file__).resolve().parent.parent / "data" / filename
    if not asset_path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return Response(
        content=asset_path.read_bytes(),
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/{slug}/week-navigation")
async def get_week_navigation(
    response: Response,
    slug: str = Path(..., min_length=1, max_length=200),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Optional fresh links: adjacent publications do not change this hub's revision."""
    from app.utils.container_week_navigation import read_week_navigation

    response.headers["Cache-Control"] = "no-store"
    if not containers_read_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    try:
        return await asyncio.wait_for(read_week_navigation(db, slug), timeout=3)
    except Exception:
        logger.exception("container week navigation unavailable")
        return {"slug": slug, "state": "unavailable", "previous": None, "next": None}


@router.get("/preview/machinery")
async def get_machinery_preview(
    request: Request,
    slugs: Annotated[
        Optional[str],
        Query(description="Optional comma-separated candidate slugs to preview."),
    ] = None,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin-only preview of switched-off #12288 grouping & container machinery
    candidates (NFL Week, Oscars Best Picture, 2028 Presidential Race, Fed & Economy),
    with Ruling 227-A report-only diversity counts.

    Public readers and non-admin sessions receive 403 while
    CONTAINER_MACHINERY_SLICE1_ENABLED remains false.
    """
    from app.routes.admin_utils import _check_admin_auth
    from app.utils.container_machinery import (
        container_machinery_enabled,
        evaluate_machinery_candidates_preview,
    )

    if not await _check_admin_auth(None, request, db, allow_readonly=True):
        raise HTTPException(status_code=403, detail="Admin authentication required")
    wanted = (
        [s.strip() for s in slugs.split(",") if s.strip()]
        if slugs is not None
        else None
    )
    items = await evaluate_machinery_candidates_preview(db, slugs=wanted)
    return {
        "public_switch_enabled": container_machinery_enabled(),
        "count": len(items),
        "items": items,
    }


@router.get("/preview/kit-v1")
async def get_kit_v1_preview(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin-only preview of Kit v1 (Ruling 366: B & 367: A) worked examples."""
    from app.routes.admin_utils import _check_admin_auth
    from app.utils.kit_v1_spec import build_kit_v1_worked_examples

    if not await _check_admin_auth(None, request, db):
        raise HTTPException(status_code=403, detail="Admin authentication required")
    return build_kit_v1_worked_examples()


@router.get("/preview/kit-pages")
async def get_kit_container_pages_preview(
    request: Request,
    deck_id: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin-only preview of Decision 386: A dynamic Kit container pages (read-only from Redis)."""
    from app.routes.admin_utils import _check_admin_auth
    from app.utils.container_cache_keys import (
        CONTAINER_PREVIEWS_DECK_KEY_PREFIX,
        CONTAINER_PREVIEWS_REDIS_KEY,
    )
    from app.tasks.redis_state import get_redis_client

    if not await _check_admin_auth(None, request, db):
        raise HTTPException(status_code=403, detail="Admin authentication required")

    requested_deck_id = (deck_id or "").strip() or None
    redis_key = (
        f"{CONTAINER_PREVIEWS_DECK_KEY_PREFIX}{requested_deck_id}"
        if requested_deck_id
        else CONTAINER_PREVIEWS_REDIS_KEY
    )

    try:
        rc = get_redis_client()
    except Exception as exc:
        logger.warning("kit-pages preview Redis client lookup failed: %s", exc, exc_info=True)
        return {
            "kit_page_version": 1,
            "status": "error",
            "error": "Could not connect to preview cache.",
            "deck_id": requested_deck_id,
            "snapshot_captured_at": None,
            "covered_ids_count": 0,
            "coverage_partial": False,
            "coverage_failed_reads": [],
            "timings_ms": None,
            "count": 0,
            "pages": [],
            "ranked_audit": [],
        }

    if rc is None:
        logger.warning("kit-pages preview Redis client unavailable")
        return {
            "kit_page_version": 1,
            "status": "error",
            "error": "Preview cache client is unavailable.",
            "deck_id": requested_deck_id,
            "snapshot_captured_at": None,
            "covered_ids_count": 0,
            "coverage_partial": False,
            "coverage_failed_reads": [],
            "timings_ms": None,
            "count": 0,
            "pages": [],
            "ranked_audit": [],
        }

    try:
        cached_raw = rc.get(redis_key)
    except Exception:
        logger.warning("kit-pages preview Redis read failed", exc_info=True)
        return {
            "kit_page_version": 1,
            "status": "error",
            "error": "Could not read preview container deck from Redis.",
            "deck_id": requested_deck_id,
            "snapshot_captured_at": None,
            "covered_ids_count": 0,
            "coverage_partial": False,
            "coverage_failed_reads": [],
            "timings_ms": None,
            "count": 0,
            "pages": [],
            "ranked_audit": [],
        }

    if cached_raw:
        try:
            cached = json.loads(cached_raw)
        except (TypeError, ValueError):
            logger.warning("kit-pages preview Redis payload invalid JSON", exc_info=True)
            return {
                "kit_page_version": 1,
                "status": "error",
                "error": "Stored preview container deck payload could not be parsed.",
                "deck_id": requested_deck_id,
                "snapshot_captured_at": None,
                "covered_ids_count": 0,
                "coverage_partial": False,
                "coverage_failed_reads": [],
                "timings_ms": None,
                "count": 0,
                "pages": [],
                "ranked_audit": [],
            }
        if isinstance(cached, dict):
            pages = cached.get("pages") or []
            ranked_audit = list(cached.get("ranked_audit") or [])
            if pages:
                return {
                    "kit_page_version": 1,
                    "status": "ready",
                    "deck_id": cached.get("deck_id"),
                    "snapshot_captured_at": cached.get("updated_at"),
                    "covered_ids_count": int(cached.get("covered_ids_count") or 0),
                    "coverage_partial": bool(cached.get("coverage_partial")),
                    "coverage_failed_reads": list(cached.get("coverage_failed_reads") or []),
                    "timings_ms": cached.get("timings_ms"),
                    "count": len(pages),
                    "pages": pages,
                    "ranked_audit": ranked_audit,
                }
            return {
                "kit_page_version": 1,
                "status": "not_built_yet",
                "deck_id": cached.get("deck_id") or requested_deck_id,
                "snapshot_captured_at": cached.get("updated_at"),
                "covered_ids_count": int(cached.get("covered_ids_count") or 0),
                "coverage_partial": bool(cached.get("coverage_partial")),
                "coverage_failed_reads": list(cached.get("coverage_failed_reads") or []),
                "timings_ms": cached.get("timings_ms"),
                "count": 0,
                "pages": [],
                "ranked_audit": ranked_audit,
            }

    return {
        "kit_page_version": 1,
        "status": "not_built_yet",
        "deck_id": requested_deck_id,
        "snapshot_captured_at": None,
        "covered_ids_count": 0,
        "coverage_partial": False,
        "coverage_failed_reads": [],
        "timings_ms": None,
        "count": 0,
        "pages": [],
        "ranked_audit": [],
    }


async def _build_live_real_sets_audit_report(
    db: AsyncSession,
    *,
    request: Request | None = None,
    now: datetime | None = None,
    feed_getter: Callable[..., Awaitable[Any]] | None = None,
    container_getter: Callable[..., Awaitable[Any]] | None = None,
    discovery_reader: Callable[..., Awaitable[Any]] | None = None,
    roundup_producers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble live Discover bundles + public containers without cross-module import cycles."""
    from starlette.requests import Request as StarletteRequest
    from starlette.responses import Response as StarletteResponse

    from app.services.container_discovery import discover_collections
    from app.utils.container_machinery import _default_art_resolver
    from app.utils.kit_v1_set_builder import build_real_sets_audit_report
    from app.utils.roundup_containers import ROUNDUP_PRODUCERS

    feed_fn = feed_getter
    if feed_fn is None and request is not None:
        app_obj = getattr(request, "app", None)
        for route in getattr(app_obj, "routes", None) or ():
            ep = getattr(route, "endpoint", None)
            if getattr(ep, "__name__", None) == "get_feed":
                feed_fn = ep
                break

    bundles: list[dict[str, Any]] = []
    if feed_fn is not None:
        feed_req = request or StarletteRequest(
            {"type": "http", "method": "GET", "path": "/api/feed", "headers": []}
        )
        feed_payload = await feed_fn(
            response=StarletteResponse(),
            request=feed_req,
            limit=200,
            offset=0,
            sport=None,
            category=None,
            include_events=True,
            include_futures=True,
            my_teams_only=False,
            mode=None,
            tags=None,
            event_pct=None,
            edition=None,
            debug=False,
            debug_ground_truth=False,
            debug_personalization=False,
            exclude_reviewed=False,
            reviewer=None,
            reviewed_surface=None,
            machinery="1",
            secret=None,
            db=db,
            user=None,
        )
        items = (feed_payload.get("items") or []) if isinstance(feed_payload, dict) else []
        bundles = [it for it in items if isinstance(it, dict) and it.get("type") == "bundle"]

    slugs: list[str] = []
    seen_slugs: set[str] = set()
    for b in bundles:
        c_slug = str(((b.get("data") or {}).get("collection_ref") or {}).get("slug") or "").strip()
        if c_slug and c_slug not in seen_slugs:
            seen_slugs.add(c_slug)
            slugs.append(c_slug)
    try:
        disc_fn = discovery_reader or discover_collections
        disc = await disc_fn(db, limit=60)
        for col in disc.collections or ():
            c_slug = str((col or {}).get("slug") or "").strip()
            if c_slug and c_slug not in seen_slugs:
                seen_slugs.add(c_slug)
                slugs.append(c_slug)
    except Exception as exc:
        logger.warning("kit-v1 real-sets discovery read degraded: %s", exc)
    for c_slug in sorted(roundup_producers or ROUNDUP_PRODUCERS):
        if c_slug not in seen_slugs:
            seen_slugs.add(c_slug)
            slugs.append(c_slug)

    get_c = container_getter or _get_container
    containers_map: dict[str, dict[str, Any]] = {}
    for c_slug in slugs:
        try:
            payload = await get_c(
                c_slug, True, None, None, None, None, None, None, True, db
            )
            if isinstance(payload, StarletteResponse):
                payload = json.loads(bytes(payload.body).decode("utf-8"))
            if isinstance(payload, dict) and (payload.get("sections") or payload.get("container")):
                containers_map[c_slug] = payload
        except HTTPException as exc:
            logger.debug("kit-v1 real-sets container %s skipped (http): %s", c_slug, exc.detail)
            continue
        except Exception as exc:
            logger.warning("kit-v1 real-sets container %s skipped: %s", c_slug, exc)
            continue

    return build_real_sets_audit_report(
        {"bundles": bundles, "containers": containers_map},
        now=now,
        resolver=_default_art_resolver(),
    )


KIT_V1_REAL_SETS_PREVIEW_REDIS_KEY = "kit_v1_real_sets:preview:v1"
KIT_V1_REAL_SETS_PREVIEW_TTL_S = 7 * 86400


def _decode_kit_v1_preview_payload(raw: Any) -> Optional[dict]:
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def read_saved_kit_v1_real_sets_preview() -> Optional[dict]:
    """Read the worker-built Kit v1 real-sets preview snapshot from Redis.

    Never computes inline on a web worker (#13551 / H12 protection).
    """
    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    try:
        client = await get_shared_async_redis()
        res = await bounded_redis_call(
            lambda: client.get(KIT_V1_REAL_SETS_PREVIEW_REDIS_KEY)
        )
        if res.is_ok:
            return _decode_kit_v1_preview_payload(res.value)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — fail open to explicit not_built_yet payload
        logger.debug("kit-v1-real-sets preview Redis read failed", exc_info=True)
    return None


def write_saved_kit_v1_real_sets_preview_sync(report: dict) -> bool:
    """Persist a worker-built Kit v1 real-sets audit snapshot into Redis."""
    from app.tasks.redis_state import get_redis_client

    payload = dict(report)
    payload.setdefault("status", "ready")
    payload.setdefault("served_from", "worker_redis")
    encoded = json.dumps(payload, default=str, ensure_ascii=False)
    try:
        client = get_redis_client()
        client.set(
            KIT_V1_REAL_SETS_PREVIEW_REDIS_KEY,
            encoded,
            ex=KIT_V1_REAL_SETS_PREVIEW_TTL_S,
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning("kit-v1-real-sets preview Redis write failed", exc_info=True)
        return False


def _kit_v1_not_built_yet_payload() -> dict:
    return {
        "kit_version": 1,
        "status": "not_built_yet",
        "served_from": "none",
        "message": (
            "No worker-built Kit v1 real-sets snapshot is saved in Redis yet. "
            "Trigger POST /api/containers/preview/kit-v1-real-sets/refresh "
            "(or click 'Refresh snapshot on worker') to build it off-web."
        ),
        "generated_at": None,
        "snapshot_captured_at": None,
        "build_elapsed_s": None,
        "total_sets": 0,
        "fitting_count": 0,
        "kept_today_count": 0,
        "top_10": [],
        "fitting_beyond_top_10": [],
        "alex_question_examples": [],
        "kept_today": [],
    }


@router.get("/preview/kit-v1-real-sets")
async def get_kit_v1_real_sets_preview(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin-only read of the worker-built Kit v1 real-sets preview snapshot (#13551).

    Strictly reads Redis and returns `status="not_built_yet"` on miss — never runs
    the 76-container live audit inline on the web dyno (Heroku 30s H12 budget).
    """
    from app.routes.admin_utils import _check_admin_auth

    if not await _check_admin_auth(None, request, db):
        raise HTTPException(status_code=403, detail="Admin authentication required")
    cached = await read_saved_kit_v1_real_sets_preview()
    if cached is None:
        return _kit_v1_not_built_yet_payload()
    result = dict(cached)
    result.setdefault("status", "ready")
    result.setdefault("served_from", "worker_redis")
    return result


@router.post("/preview/kit-v1-real-sets/refresh")
async def refresh_kit_v1_real_sets_preview_endpoint(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Enqueue background worker refresh of the Kit v1 real-sets preview (#13551)."""
    from app.routes.admin_utils import _check_admin_auth
    from app.tasks import refresh_kit_v1_real_sets_preview

    if not await _check_admin_auth(None, request, db):
        raise HTTPException(status_code=403, detail="Admin authentication required")
    task = refresh_kit_v1_real_sets_preview.delay()
    return {
        "status": "queued",
        "task": "app.tasks.refresh_kit_v1_real_sets_preview",
        "queue": "background",
        "task_id": getattr(task, "id", None),
        "message": "Queued worker build for the Kit v1 real-sets snapshot. Reload in ~15-30s.",
    }


#: One page of Discover is 20 cards, about half of them grouped (~0.3 MB).
KIT_DISCOVER_MAX_CARDS = 24
KIT_DISCOVER_MAX_BYTES = 2_000_000
KIT_DISCOVER_DEADLINE_S = 4.0


def _build_kit_discover_answers(raw: bytes) -> dict[str, Any]:
    """Decode the page's cards and build their kit cards. Runs off the event loop."""
    from datetime import datetime, timezone

    from app.utils.kit_discover_cards import discover_art_resolver, kit_cards_for_discover

    try:
        sent = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="The body is not JSON") from exc
    cards = sent.get("cards") if isinstance(sent, dict) else None
    if (
        not isinstance(cards, list)
        or not 0 < len(cards) <= KIT_DISCOVER_MAX_CARDS
        or not all(isinstance(c, dict) and isinstance(c.get("key"), str) for c in cards)
    ):
        raise HTTPException(
            status_code=400, detail=f"Send 1 to {KIT_DISCOVER_MAX_CARDS} cards, each with a key"
        )
    started = perf_counter()
    answers = kit_cards_for_discover(
        cards, now=datetime.now(timezone.utc), resolver=discover_art_resolver()
    )
    return {
        "kit_version": 1,
        "count": len(answers),
        "fitting": sum(1 for a in answers.values() if a["fits"]),
        "build_ms": round((perf_counter() - started) * 1000, 1),
        "cards": answers,
    }


@router.post("/preview/kit-discover")
async def build_kit_discover_preview(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Owner preview: the Kit v1 look of each grouped card a Discover page holds (#13551).

    The page behind ``?kit=1`` sends its own cards, so the numbers and members
    are the ones on its screen. A POST only because the cards do not fit in an
    address: nothing is stored, no feed or collection is read, no model runs.
    """
    from app.routes.admin_utils import _check_admin_auth

    if not await _check_admin_auth(None, request, db):
        raise HTTPException(status_code=403, detail="Admin authentication required")
    declared = request.headers.get("content-length") or "0"
    too_big = not declared.isdigit() or int(declared) > KIT_DISCOVER_MAX_BYTES
    raw = b"" if too_big else await request.body()
    if too_big or len(raw) > KIT_DISCOVER_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Too many cards in one read")
    response.headers["Cache-Control"] = "no-store"
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_build_kit_discover_answers, raw), timeout=KIT_DISCOVER_DEADLINE_S
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=503, detail="The kit cards took too long") from exc


@router.get("/{slug}")
async def get_container(
    slug: str = Path(..., min_length=1, max_length=200),
    include_children: bool = Query(
        True, description="Include members of nested containers (draws)."
    ),
    # Theme parameters remain ignored by sports hubs (#9935).
    revision: Annotated[Optional[str], Query(description="The revision paged so far.")] = None,
    cursor: Annotated[Optional[str], Query(description="The previous page's next_cursor.")] = None,
    limit: Annotated[Optional[str], Query(description="Markets per continuation page.")] = None,
    market_revision: Annotated[Optional[str], Query(description="The NFL market page's revision.")] = None,
    market_cursor: Annotated[Optional[str], Query(description="The NFL market page's next_cursor.")] = None,
    market_limit: Annotated[Optional[str], Query(description="NFL markets per continuation page.")] = None,
    compact: bool = True,
    debug_timing: bool = False,
    db: AsyncSession = Depends(get_db),
    request: Request = None,
) -> dict:
    """One published collection: header, nested collections, and its members as
    familiar cards grouped by class.

    ``include_children=false`` keeps only the collection's own members; the
    published read itself is unchanged, so the revision still covers the draws.
    ``revision`` / ``cursor`` / ``limit`` page theme collections; sports hubs
    ignore them. NFL-week markets use the separate ``market_`` parameters.

    NFL weeks default to all games plus twelve ranked market cards. Remaining
    markets are requested through ``page.next_url``. ``compact=false`` retains
    the explicit full-inventory read. All forms honor published membership.

    ``debug_timing=true`` adds request-local overlapping wall times to a
    header. It uses the ordinary cache key, statements and response bytes.
    """
    timings = {} if debug_timing else None
    token = _stage_timings.set(timings)
    http_read = _container_http_read.set(True)
    try:
        with _time_stage("total"):
            if (
                request is not None
                and isinstance(slug, str)
                and containers_read_enabled()
            ):
                from app.utils.container_machinery import (
                    container_machinery_enabled,
                    is_machinery_candidate_slug,
                    serve_machinery_candidate_preview,
                )

                if not container_machinery_enabled() and is_machinery_candidate_slug(slug):
                    from app.routes.admin_utils import _check_admin_auth

                    if await _check_admin_auth(None, request, db):
                        preview = await serve_machinery_candidate_preview(
                            slug, db, include_children=include_children
                        )
                        if preview is not None:
                            result = preview["container"]
                            if timings is not None and not isinstance(result, Response):
                                result = Response(content=_render(result), media_type="application/json")
                            if timings is not None:
                                result.headers["X-Container-Timing"] = ";".join(
                                    f"{name}={elapsed:.1f}" for name, elapsed in sorted(timings.items())
                                ) + ";basis=overlapping_wall_ms"
                            return result

            if isinstance(slug, str) and containers_read_enabled():
                from app.utils.discovered_child_collections import (
                    attach_discovered_theme_children,
                    event_hub_child_discovery_enabled,
                    is_discovered_child_collection_slug,
                    serve_discovered_child_collection,
                )

                def _has_admin_header(req: Optional[Request]) -> bool:
                    if req is None:
                        return False
                    hdrs = getattr(req, "headers", None) or {}
                    return bool(hdrs.get("Authorization") or hdrs.get("X-Admin-Secret"))

                if is_discovered_child_collection_slug(slug):
                    allow_child = event_hub_child_discovery_enabled()
                    if not allow_child and _has_admin_header(request):
                        from app.routes.admin_utils import _check_admin_auth

                        allow_child = await _check_admin_auth(None, request, db)
                    if allow_child:
                        result = await serve_discovered_child_collection(
                            slug, db, include_children=include_children
                        )
                        if timings is not None and not isinstance(result, Response):
                            result = Response(content=_render(result), media_type="application/json")
                        if timings is not None:
                            result.headers["X-Container-Timing"] = ";".join(
                                f"{name}={elapsed:.1f}" for name, elapsed in sorted(timings.items())
                            ) + ";basis=overlapping_wall_ms"
                        return result

            result = await _get_container(
                slug, include_children, revision, cursor, limit,
                market_revision, market_cursor, market_limit, compact, db,
            )
            if (
                isinstance(result, dict)
                and result.get("state") == READ_PUBLISHED
                and _is_theme_edition(result.get("edition"))
                and include_children
                and cursor is None
            ):
                from app.utils.discovered_child_collections import (
                    attach_discovered_theme_children,
                    event_hub_child_discovery_enabled,
                )

                allow_theme_children = event_hub_child_discovery_enabled()
                if (
                    not allow_theme_children
                    and request is not None
                    and ((getattr(request, "headers", None) or {}).get("Authorization")
                         or (getattr(request, "headers", None) or {}).get("X-Admin-Secret"))
                ):
                    from app.routes.admin_utils import _check_admin_auth

                    allow_theme_children = await _check_admin_auth(None, request, db)
                if allow_theme_children:
                    await attach_discovered_theme_children(
                        result, db, include_children=include_children
                    )
            if timings is not None and not isinstance(result, Response):
                result = Response(content=_render(result), media_type="application/json")
        if timings is not None:
            # A fresh Response is built even for hits; request timings are
            # never stored in the shared body or another caller's headers.
            result.headers["X-Container-Timing"] = ";".join(
                f"{name}={elapsed:.1f}" for name, elapsed in sorted(timings.items())
            ) + ";basis=overlapping_wall_ms"
        return result
    finally:
        _container_http_read.reset(http_read)
        _stage_timings.reset(token)


async def _get_container(
    slug: str, include_children: bool, revision: Optional[str], cursor: Optional[str], limit: Optional[str],
    market_revision: Optional[str], market_cursor: Optional[str], market_limit: Optional[str],
    compact: bool, db: AsyncSession,
) -> dict | Response:
    if not containers_read_enabled() or (slug == MIDTERMS_SLUG and not midterms_enabled()):
        raise HTTPException(status_code=404, detail="Not found")

    from app.utils.roundup_containers import (
        ROUNDUP_PRODUCERS,
        ensure_optional_roundup_candidates,
        serve_roundup,
    )

    ensure_optional_roundup_candidates()

    if slug in ROUNDUP_PRODUCERS:
        return await serve_roundup(slug, db, include_children=include_children)

    if event_relations.EVENT_HUB_SLUG.fullmatch(slug):
        reader = event_relations.hub_reader
        pages = await reader.published_hubs(slug=slug, budget=0.65) if reader is not None else []
        if not pages:
            raise HTTPException(status_code=404, detail="Not found")
        return pages[0]

    edition = edition_for_slug(slug)
    compact = compact and (edition or {}).get("kind") == EDITION_NFL_WEEK
    with _time_stage("published_read"):
        if slug == MIDTERMS_SLUG or _is_theme_edition(edition):
            published = await read_published(db, slug)
        elif compact:
            published = await read_published(db, slug, include_headers=True, inline_schema=True)
        else:
            published = await read_published(db, slug, include_headers=True)
    if published.state == READ_UNAVAILABLE:
        raise HTTPException(
            status_code=404, detail={"state": READ_UNAVAILABLE, "slug": slug}
        )

    payload = _state_payload(published, edition)
    base_empty = _base_empty(published.slug)
    if published.state not in (READ_PUBLISHED, READ_EMPTY):
        # unpublished / withdrawn: nothing a reader could open, not even the
        # nested collections — no member and no path leaks out of a collection
        # that is not for readers.
        return {**payload, **base_empty}

    if _is_theme_edition(edition):
        return await _serve_theme_page(
            db, published, edition, revision=revision, cursor=cursor, limit=limit
        )
    if slug == MIDTERMS_SLUG:
        from app.utils.register_closest import (
            register_closest_enabled,
            select_register_closest,
        )

        ids = {m["id"] for m in published.members if m.get("type") == MEMBER_MARKET} & set(MARKET_IDS)
        cards, twins, twin_report = await load_midterms_cards(db, ids)
        sections, withheld = present_midterms_sections(published.members, cards, twins)
        children = (
            midterms_children(sections, include_children=include_children)
            if register_closest_enabled()
            and getattr(select_register_closest(cards), "members", None)
            else []
        )
        result = {**payload, **base_empty,
                  "container": {"id": published.container_id, "slug": slug, "name": MANIFEST["title"]},
                  "subtitle": MANIFEST["subtitle"], "sections": sections,
                  "children": children,
                  "member_count": sum(s["count"] for s in sections), "withheld": withheld,
                  "withheld_count": len(withheld), "assembled": bool(published.members),
                  "twin_report": twin_report}
        result["discover_pin"] = midterms_pin(result)
        from app.utils.roundup_containers import select_more_sets

        midterms_excluded = {slug} | {
            str(ch.get("slug")) for ch in children if isinstance(ch, dict) and ch.get("slug")
        }
        more_sets = await select_more_sets(
            db, exclude_slugs=midterms_excluded, current_slug=slug, current_category="politics"
        )
        if more_sets:
            result["more_sets"] = more_sets
        return result

    if (edition or {}).get("kind") == EDITION_NFL_WEEK and any(
        value is not None for value in (market_revision, market_cursor, market_limit)
    ):
        if not compact:
            raise _bad_request("paging_requires_compact")
        page = _week_page_params(
            published, include_children, market_revision, market_cursor, market_limit
        )
        return await _build_published_payload(
            db, published, include_children, compact=True, week_page=page
        )
    if not container_read_cache_enabled():
        return await _build_published_payload(db, published, include_children, compact=compact)
    return await _serve_cached(db, slug, published, include_children, compact=compact)


# Keep at most one first-page market read per worker on a second connection.
_week_market_read_slot = asyncio.Semaphore(1)
_WEEK_MARKET_CHECKOUT_SECONDS = 0.15
_WeekMarketRead = tuple[WeekMarketPreview, tuple[dict, dict, dict]]


def _week_market_read_engine(db: AsyncSession) -> AsyncEngine | None:
    engine = getattr(db, "bind", None)
    if _week_market_read_slot.locked() or not isinstance(engine, AsyncEngine):
        return None
    try:
        has_capacity = engine.pool.checkedout() < engine.pool.size()
    except (AttributeError, NotImplementedError):
        # Some pool implementations do not report available capacity.
        return None
    return engine if has_capacity else None


@_timed_read("market_descriptors")
async def _read_week_market_summaries(
    db: AsyncSession, market_ids: list[int]
) -> dict[int, MarketSummary]:
    # Continuation passes only its page. Entry preparation ranks the eligible
    # members without loading their outcomes.
    rows = (
        await db.execute(
            text(
                "SELECT id, event_id, name, external_id, volume_24h, volume "
                "FROM futures_markets WHERE id = ANY(:market_ids)"
            ),
            {"market_ids": market_ids},
        )
    ).fetchall()
    return {int(row[0]): MarketSummary(*row) for row in rows}


async def _read_week_market_plan(
    db: AsyncSession, members: list[dict], market_ids: list[int], event_ids: set[int],
) -> WeekMarketPreview:
    summaries = await _read_week_market_summaries(db, market_ids)
    return plan_market_preview(members, summaries, event_ids)


async def _read_week_market_cards(
    db: AsyncSession, members: list[dict], market_ids: list[int], event_ids: set[int],
    preview: WeekMarketPreview | None,
) -> _WeekMarketRead:
    if preview is None:
        preview = await _read_week_market_plan(db, members, market_ids, event_ids)
    return preview, await _hydrate_market_cards(db, preview.selected, nfl_week=True)


async def _close_week_market_session(db: AsyncSession) -> None:
    close = asyncio.create_task(db.close())
    cancelled = None
    while not close.done():
        try:
            await asyncio.shield(close)
        except asyncio.CancelledError as exc:
            # Keep returning the connection even during repeated cancellations.
            cancelled = exc
    close.result()
    if cancelled is not None:
        raise cancelled


async def _read_week_cards_in_parallel(
    engine: AsyncEngine, db: AsyncSession, event_ids: list[int], market_ids: list[int],
    members: list[dict], preview: WeekMarketPreview | None,
) -> tuple[tuple[dict, dict], _WeekMarketRead] | None:
    # Both read chains use only published IDs. Canonical event references stay
    # on the request session so the build uses at most two connections.
    async with _week_market_read_slot:
        side = async_sessionmaker(engine, expire_on_commit=False)()
        try:
            try:
                with _time_stage("market_pool_wait"):
                    async with asyncio.timeout(_WEEK_MARKET_CHECKOUT_SECONDS):
                        await side.connection()
            except (OSError, PoolTimeoutError, DBAPIError):
                # An unavailable side connection does not prevent the primary
                # connection from serving the page.
                return None
            async with asyncio.TaskGroup() as reads:
                markets = reads.create_task(
                    _read_week_market_cards(side, members, market_ids, set(event_ids), preview),
                    name="container-week-market-cards",
                )
                games = await _hydrate_event_cards(
                    db, event_ids, compact=True, concurrent_references=False,
                )
            return games, markets.result()
        finally:
            await _close_week_market_session(side)


async def _build_published_payload(
    db: AsyncSession, published, include_children: bool, compact: bool = False,
    week_page: Optional[tuple] = None,
    prepared_preview: PreparedWeekMarketPreview | None = None,
    week_leaders: WeekLeaders | None = None,
) -> dict:
    """The full 200 for a ``published`` / ``empty`` read — the uncached build."""
    payload = _state_payload(published, edition_for_slug(published.slug))
    with _time_stage("header"):
        head = next(
            (row for row in published.header_rows if row[0] == published.container_id), None
        )
        header = _container_header(head) if head is not None else None
        children = [
            {
                "id": int(c[0]),
                "kind": c[1],
                "name": c[2],
                "slug": c[3],
                "status": c[5],
                "publication_state": c[9],
                "edition": edition_for_slug(c[3]),
                "destination": container_destination(c[3]) if c[9] == READ_PUBLISHED else None,
            }
            for c in published.header_rows
            if c[0] != published.container_id
        ]

    members = _scoped_members(published, include_children)

    event_ids = sorted({int(m["id"]) for m in members if m.get("type") == MEMBER_EVENT})
    market_ids = sorted({int(m["id"]) for m in members if m.get("type") == MEMBER_MARKET})
    all_market_ids = list(market_ids)
    preview = prepared_preview.plan if prepared_preview is not None else None
    first_week_page = compact and week_page is None and bool(market_ids)
    market_engine = _week_market_read_engine(db) if first_week_page and event_ids else None
    parallel = await _read_week_cards_in_parallel(
        market_engine, db, event_ids, market_ids, members, preview
    ) if market_engine is not None else None
    if parallel is None:
        event_cards, event_failed = await _hydrate_event_cards(
            db, [] if week_page is not None else event_ids,
            compact=compact,
            concurrent_references=compact and not first_week_page,
        )
        market_rows = None
    else:
        (event_cards, event_failed), (preview, market_rows) = parallel
    related_counts = {}
    unclassified_count = 0
    week_metadata = ({
        "counts": {"market_count": 0, "selected_market_count": 0, "deferred_market_count": 0},
        "page": {"kind": "nfl_week_markets", "limit": week_page[2] if week_page else PREVIEW_LIMIT,
                 "next_cursor": None, "next_url": None},
    } if compact else None)
    if compact and market_ids:
        after, excluded, page_limit = week_page or (0, [], PREVIEW_LIMIT)
        candidates = [mid for mid in market_ids if mid > after and mid not in excluded]
        if week_page is None:
            if preview is None:
                preview = await _read_week_market_plan(db, members, market_ids, set(event_ids))
            selected = preview.selected
            classes = preview.classes_by_market
            excluded = selected
            related_counts = {
                event_id: count for event_id, count in preview.related_by_event.items()
                if event_id in event_cards
            }
            unclassified_count = sum(
                count for event_id, count in preview.unclassified_by_event.items()
                if event_id in event_cards
            )
        else:
            selected = candidates[:page_limit]
            summaries = await _read_week_market_summaries(db, selected)
            classes = market_member_classes(summaries, selected, set(event_ids))
            after = selected[-1] if selected else after
            members = [m for m in members if m.get("type") == MEMBER_MARKET]
        remaining = [mid for mid in all_market_ids if mid > after and mid not in excluded]
        next_cursor = encode_week_cursor(
            published.container_id, published.revision, not include_children, after, excluded
        ) if remaining else None
        week_metadata = {
            "counts": {"market_count": len(all_market_ids), "selected_market_count": len(selected),
                       "deferred_market_count": len(remaining)},
            "page": {"kind": "nfl_week_markets", "limit": page_limit, "next_cursor": next_cursor,
                     "next_url": f"/api/containers/{published.slug}?" + urlencode({
                         "market_cursor": next_cursor, "market_revision": published.revision,
                         "market_limit": page_limit if week_page is not None else PAGE_DEFAULT,
                         "include_children": str(include_children).lower(),
                     }) if next_cursor else None},
        }
        members = presented_members(members, selected, classes)
        market_ids = selected
    if market_rows is None:
        market_rows = await _hydrate_market_cards(
            db, market_ids, nfl_week=(payload["edition"] or {}).get("kind") == EDITION_NFL_WEEK
        )
    market_cards, market_event_ids, market_failed = market_rows
    sections, withheld = present_sections(
        members,
        event_cards=event_cards,
        market_cards=market_cards,
        market_event_ids=market_event_ids,
        failed={**event_failed, **market_failed},
        order_classes=order_classes,
        unclassified=CLASS_UNCLASSIFIED,
    )
    for section in sections:
        for member in section["members"]:
            if member["type"] == MEMBER_EVENT and member["id"] in related_counts:
                member["related_count"] = related_counts[member["id"]]
    member_count = sum(s["count"] for s in sections)
    if header is not None and len(event_cards) == len(event_ids):
        from app.utils.container_presentation import nfl_week_title

        header["name"] = nfl_week_title(
            header["name"], published.slug,
            (card.get("commence_time") for card in event_cards.values()),
        )
    result = {
        **payload,
        "container": header,
        "children": children,
        "sections": sections,
        "member_count": member_count,
        "withheld": withheld,
        "withheld_count": len(withheld),
        # Kept for released readers of the pre-#9636 shape: true when the
        # published read returned any member at all, withheld or not.
        "assembled": bool(members),
        "known_classes": sorted(EDGE_CLASSES if published.slug == MIDTERMS_SLUG else EDGE_CLASSES - SECTION_CLASSES),
    }
    if compact and week_page is None:
        result["related_summary"] = {
            "count": sum(related_counts.values()),
            "unclassified_count": unclassified_count,
        }
    if week_metadata is not None:
        result.update(week_metadata)
    if week_page is None and published.state == READ_PUBLISHED:
        from app.utils.roundup_containers import select_more_sets

        hub_excluded = {published.slug} | {
            str(ch.get("slug")) for ch in children if isinstance(ch, dict) and ch.get("slug")
        }
        more_sets = await select_more_sets(
            db,
            exclude_slugs=hub_excluded,
            current_slug=published.slug,
            current_category=(header or {}).get("category") if isinstance(header, dict) else None,
        )
        if more_sets:
            result["more_sets"] = more_sets
    if (
        week_page is None
        and (payload["edition"] or {}).get("kind") == EDITION_NFL_WEEK
        and week_prop_leaders_licensed()
    ):
        if week_leaders is None or week_leaders.valid_until <= time.time():
            game_ids = week_game_ids(published.members, published.container_id)
            week_leaders = unavailable_week_leaders(game_ids)
        after_games = max(
            (
                index
                for index, section in enumerate(sections, start=1)
                if any(member["type"] == MEMBER_EVENT for member in section["members"])
            ),
            default=0,
        )
        sections[after_games:after_games] = week_leaders.sections
        result["week_leaders"] = week_leaders.summary
    if week_page is None and published.state == READ_PUBLISHED:
        # #16814 / #12288 — additive, backwards-compatible Story Composer summary
        # derived strictly from already-assembled hub members (zero extra DB queries,
        # zero venue names, zero causal terms, ruling-138 probability wording).
        try:
            from app.utils.hub_story_composer import build_hub_story_stack

            result["story_ranked_modules"], result["story_commentary"] = build_hub_story_stack(
                result, now=datetime.now(timezone.utc)
            )
        except Exception as _hub_story_exc:  # noqa: BLE001 — additive brief never breaks a hub
            logger.warning(
                "container %s: hub_story_composer skipped (%s)",
                published.slug,
                _hub_story_exc,
            )
    return result


def _scoped_members(published, include_children: bool) -> list[dict]:
    if include_children:
        return list(published.members)
    return [m for m in published.members if m.get("container_id") == published.container_id]


async def _prepare_week_market_preview(db: AsyncSession, published) -> PreparedWeekMarketPreview | None:
    members = _scoped_members(published, True)
    market_ids = sorted({int(m["id"]) for m in members if m.get("type") == MEMBER_MARKET})
    if not market_ids:
        return None
    event_ids = {int(m["id"]) for m in members if m.get("type") == MEMBER_EVENT}
    observed_at = time.time()
    plan = await _read_week_market_plan(db, members, market_ids, event_ids)
    return PreparedWeekMarketPreview(observed_at, plan)


def _week_page_params(published, include_children, revision, cursor, limit) -> tuple:
    size = PAGE_DEFAULT
    if limit is not None:
        if not isinstance(limit, str) or len(limit) > 4 or not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= PAGE_MAX:
            raise _bad_request("invalid_limit")
        size = int(limit)
    if revision is not None and revision != str(published.revision):
        raise HTTPException(status_code=409, detail={"reason": "revision_moved", "revision": published.revision})
    if cursor is None:
        return 0, [], size
    decoded = decode_week_cursor(cursor)
    if decoded is None:
        raise _bad_request("invalid_cursor")
    cid, rev, own, after, excluded = decoded
    if cid != published.container_id or own != (not include_children):
        raise _bad_request("cursor_scope_mismatch")
    if rev != published.revision:
        raise HTTPException(status_code=409, detail={"reason": "revision_moved", "revision": published.revision})
    return after, excluded, size


# ---------------------------------------------------------------------------
# #9982 — the served bytes, cached per (slug, revision)
# ---------------------------------------------------------------------------
#
# Week 4 (3,479 members) took ~5 s to build on every request, and the web hub
# re-reads on every Back. The published read above stays on the request path —
# it is what names the revision — and only the hydration and rendering behind
# it are cached, keyed on that revision, so a republish is never served stale
# membership. Policy and envelope: ``app.utils.container_read_cache``.
#
# Two tiers: a small process-local one (a Back on the same worker costs
# nothing) and Redis (another worker's build is one GET away). Both fail OPEN —
# a Redis stall or a malformed entry means "build it", never an error. A stale
# entry inside its servable window is served at once and ONE rebuild runs in
# the background, so the next reader gets fresh cards without waiting.

#: A Week 4 body is ~3.5 MB raw, so the process-local tier stays small.
_LOCAL_MAX_ENTRIES = 4
_local_entries: dict = {}

#: How long a request waits on another request's in-flight build of the same
#: key before answering 503 "building" — well under the web client's 12 s
#: abort. A waiter never starts a second build while the owner is live.
_COALESCE_WAIT_S = 8.0


_COMPACT_JSON_LEAF_TYPES = frozenset((str, int, float, bool, type(None), date, datetime, Decimal))


def _can_encode_compact_week_directly(value: Any) -> bool:
    """Check when encoding the leaves gives the same bytes as walking the tree."""
    kind = type(value)
    if kind in _COMPACT_JSON_LEAF_TYPES:
        return True
    if kind is dict:
        for key, item in value.items():
            # FastAPI filters SQLAlchemy keys and normalizes non-string keys.
            if (
                type(key) is not str
                or key.startswith("_sa")
                or not _can_encode_compact_week_directly(item)
            ):
                return False
        return True
    if kind is list or kind is tuple:
        return all(map(_can_encode_compact_week_directly, value))
    # Subclasses (including enums) and other objects go through FastAPI.
    return False


def _render(payload: dict, *, compact_week: bool = False) -> bytes:
    """The bytes FastAPI's default ``JSONResponse`` renders for ``payload``.

    On compact NFL week cache builds, let JSON encode the native tree and hand
    date, datetime and Decimal leaves to FastAPI. The uncached response and
    both branches below use the same JSON format and strict number handling.
    """
    with _time_stage("render"):
        default = None
        if compact_week and _can_encode_compact_week_directly(payload):
            default = jsonable_encoder
        else:
            payload = jsonable_encoder(payload)
        return json.dumps(
            payload,
            default=default,
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        ).encode("utf-8")


def _remember_local(key: str, entry: CachedRead) -> None:
    if key not in _local_entries and len(_local_entries) >= _LOCAL_MAX_ENTRIES:
        oldest = min(_local_entries, key=lambda k: _local_entries[k].built_at)
        _local_entries.pop(oldest, None)
    _local_entries[key] = entry


def _reset_read_cache_for_tests() -> None:
    from app.utils.discover_bundles import reset_nfl_division_roundup_cache_for_tests

    _local_entries.clear()
    reset_nfl_division_roundup_cache_for_tests()


@_timed_read("cache_lookup")
async def _load_entry(key: str, now: float) -> tuple[Optional[CachedRead], bool]:
    """``(entry, from_shared)`` — the freshest servable copy of ``key``, or None."""
    local = _local_entries.get(key)
    if local is not None and local.is_fresh(now):
        return local, False
    if local is not None and not local.is_servable(now):
        _local_entries.pop(key, None)
        local = None

    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    shared = None
    try:
        client = await get_shared_async_redis()
        res = await bounded_redis_call(lambda: client.get(key))
        if res.is_ok:
            shared = decode_entry(res.value)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — fail open: a cache read never fails a hub
        logger.debug("container hub cache: shared read failed", exc_info=True)
    if shared is not None and not shared.is_servable(now):
        shared = None
    if shared is not None and (local is None or shared.built_at > local.built_at):
        _remember_local(key, shared)
        return shared, True
    return local, False


async def _publish_shared(key: str, entry: CachedRead) -> None:
    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    ttl = max(1, int(math.ceil(entry.stale_until - time.time())))
    try:
        client = await get_shared_async_redis()
        await bounded_redis_call(
            lambda: client.set(key, encode_entry(entry), ex=ttl),
            treat_none_as_miss=False,
        )
    except Exception:  # noqa: BLE001 — publication is best-effort
        logger.debug("container hub cache: shared write failed", exc_info=True)


def _store_entry(key: str, entry: CachedRead) -> None:
    from app.utils.request_cache import schedule_background

    _remember_local(key, entry)
    schedule_background(_publish_shared(key, entry))


async def _build_entry(
    db: AsyncSession, published, include_children: bool, compact: bool = False,
    *, prepared_preview: PreparedWeekMarketPreview | None = None,
    week_leaders: WeekLeaders | None = None,
) -> CachedRead:
    # The age origin is when the build STARTED reading, not when it finished.
    built_at = time.time()
    if prepared_preview is not None:
        built_at = min(built_at, prepared_preview.observed_at)
    payload = await _build_published_payload(
        db, published, include_children, compact=compact,
        prepared_preview=prepared_preview, week_leaders=week_leaders,
    )
    fresh_until, stale_until = payload_deadlines(payload, built_at)
    if week_leaders is not None and payload.get("week_leaders") is week_leaders.summary:
        fresh_until = min(fresh_until, week_leaders.valid_until)
        stale_until = min(stale_until, week_leaders.valid_until)
    return CachedRead(
        body=_render(payload, compact_week=compact),
        built_at=built_at,
        fresh_until=fresh_until,
        stale_until=stale_until,
    )


async def _read_week_leaders(published) -> WeekLeaders | None:
    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    if (
        (edition_for_slug(published.slug) or {}).get("kind") != EDITION_NFL_WEEK
        or not week_prop_leaders_licensed()
    ):
        return None
    try:
        client = await get_shared_async_redis()
        key = week_leaders_key(published.slug, published.revision)
        result = await bounded_redis_call(lambda: client.get(key), deadline_ms=100)
        if result.is_ok:
            return decode_week_leaders(result.value, time.time())
    except Exception:
        logger.debug("NFL week: prepared leaders unavailable", exc_info=True)
    return None


async def _build_reader_entry(db, published, include_children: bool, compact: bool) -> CachedRead:
    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    leaders = await _read_week_leaders(published)
    build_options = {"week_leaders": leaders} if leaders is not None else {}
    preview = None
    if compact and include_children:
        key = container_read_cache_key(published.slug, published.revision, True, True)
        try:
            with _time_stage("market_preview_cache"):
                client = await get_shared_async_redis()
                result = await bounded_redis_call(lambda: client.get(prepared_week_preview_key(key)))
                if result.is_ok:
                    preview = decode_prepared_week_preview(result.value, time.time())
        except Exception:  # noqa: BLE001 — fall back to the ordinary complete read
            logger.debug("NFL week: prepared preview unavailable", exc_info=True)
        if preview is not None:
            market_ids = {int(m["id"]) for m in published.members if m.get("type") == MEMBER_MARKET}
            event_ids = {int(m["id"]) for m in published.members if m.get("type") == MEMBER_EVENT}
            if set(preview.plan.selected) <= market_ids and preview.plan.related_by_event.keys() <= event_ids:
                return await _build_entry(
                    db, published, include_children, compact,
                    prepared_preview=preview, **build_options,
                )
    return await _build_entry(db, published, include_children, compact=compact, **build_options)


#: Sent with a waiter's 503: by then the owner's build is seconds from landing.
_NOT_READY_RETRY_AFTER_S = 2


def _not_ready_response(state: Literal["building", "unavailable"]) -> Response:
    """A waiter's answer when it cannot be handed an entry within ``_COALESCE_WAIT_S``.

    ``building``: the owner is still hydrating, and stays the only build.
    ``unavailable``: the owner failed and the wait is spent; the next request
    takes the slot. Never a second concurrent hydration of the same key, and
    never an empty hub that would read as a collection with no games.
    """
    return Response(
        content=json.dumps({"detail": {"state": state}}, separators=(",", ":")).encode(),
        status_code=503,
        media_type="application/json",
        headers={
            "Retry-After": str(_NOT_READY_RETRY_AFTER_S),
            "Cache-Control": "no-store",
            "X-Feed-Cache": "unavailable",
        },
    )


def _cached_response(entry: CachedRead, label: str) -> Response:
    # `X-Feed-Cache` is the header the latency middleware buckets every route's
    # cache outcome by; the labels are from its allowlist.
    return Response(
        content=entry.body,
        media_type="application/json",
        headers={"X-Feed-Cache": label},
    )


async def _refresh_in_background(
    slug: str, include_children: bool, key: str, future, container_id: Optional[int],
    compact: bool = False,
) -> None:
    """Rebuild a stale entry on its own session.

    The caller claims ``future`` (``begin_build``) BEFORE scheduling this, so a
    burst of stale readers schedules one rebuild, not one per reader that
    arrived before the first task got to run.
    """
    from app.services.database import async_session_maker
    from app.utils.request_cache import finish_build

    timing_token = _stage_timings.set(None)
    result = None
    try:
        async with async_session_maker() as session:
            published = await read_published(session, slug, include_headers=True)
            if published.state in (READ_PUBLISHED, READ_EMPTY):
                entry = await _build_reader_entry(session, published, include_children, compact)
                fresh_key = container_read_cache_key(slug, published.revision, include_children, compact)
                _store_entry(fresh_key, entry)
                if fresh_key == key:
                    result = entry
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — the stale copy was already served
        # The container id, never the key: the key carries the request's slug.
        logger.warning(
            "container hub cache: background rebuild failed (container %s)",
            container_id,
            exc_info=True,
        )
    finally:
        _stage_timings.reset(timing_token)
        finish_build(key, future, result=result)


async def _serve_cached(
    db: AsyncSession, slug: str, published, include_children: bool, compact: bool = False
) -> Response:
    from app.utils.request_cache import begin_build, finish_build, schedule_background

    key = container_read_cache_key(slug, published.revision, include_children, compact)
    now = time.time()
    entry, from_shared = await _load_entry(key, now)
    if entry is not None and not entry.is_fresh(now):
        # The shared read awaited; a rebuild on this worker may have landed
        # meanwhile. Re-checked with no await between it and the claim below,
        # so a just-finished rebuild is served instead of started again.
        landed = _local_entries.get(key)
        if landed is not None and landed.is_fresh(now):
            entry, from_shared = landed, False
    if entry is not None:
        if entry.is_fresh(now):
            return _cached_response(entry, "shared_hit" if from_shared else "hit")
        leader, future = begin_build(key)
        if leader:
            schedule_background(
                _refresh_in_background(
                    slug, include_children, key, future, published.container_id, compact
                )
            )
        return _cached_response(entry, "shared_stale_hit" if from_shared else "stale_hit")

    leader, future = begin_build(key)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _COALESCE_WAIT_S
    while not leader:
        joined = None
        try:
            joined = await asyncio.wait_for(
                asyncio.shield(future), timeout=max(0.0, deadline - loop.time())
            )
        except asyncio.TimeoutError:
            # The owner is still building: it stays the ONLY build. A second
            # hydration here is what stacked 3 builds behind 1 owner (#9984).
            if not future.done():
                return _not_ready_response("building")
        except asyncio.CancelledError:
            # Our own cancellation propagates; an owner whose future was
            # cancelled under us is a failed owner, not a reason to die.
            task = asyncio.current_task()
            if not future.cancelled() or (task is not None and task.cancelling()):
                raise
        except Exception:  # noqa: BLE001 — the owner failed: retry below
            pass
        if joined is None and future.done() and not future.cancelled():
            if future.exception() is None:
                joined = future.result()  # landed in the same tick the wait expired
        if isinstance(joined, CachedRead):
            return _cached_response(joined, "coalesced")
        # The owner finished without an entry for us. A waiter woken after a
        # new owner already landed serves that, rather than building again.
        landed = _local_entries.get(key)
        if landed is not None and landed.is_fresh(time.time()):
            return _cached_response(landed, "coalesced")
        if loop.time() >= deadline:
            return _not_ready_response("unavailable")
        # Retry only by taking the slot, so the waiters a failed owner left
        # behind elect ONE new owner and the rest join it.
        leader, future = begin_build(key)

    entry = None
    try:
        entry = await _build_reader_entry(db, published, include_children, compact)
    finally:
        # Resolved on EVERY exit (request_cache's single-owner invariant); a
        # failed or cancelled build hands waiters None and they elect a new owner.
        finish_build(key, future, result=entry)
    _store_entry(key, entry)
    return _cached_response(entry, "miss")


# ---------------------------------------------------------------------------
# #9935 — a theme collection, read from its published snapshot, paged
# ---------------------------------------------------------------------------

THEME_EDITION_KINDS = frozenset({"theme_edition", "theme_continuing"})
THEME_PAGE_DEFAULT = 50
THEME_PAGE_MAX = 100


def _is_theme_edition(edition: Optional[dict]) -> bool:
    return isinstance(edition, dict) and edition.get("kind") in THEME_EDITION_KINDS


def _bad_request(reason: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"reason": reason})


def _digits(value: str) -> bool:
    return value.isascii() and value.isdigit()


def _parse_theme_params(
    revision: Optional[str], cursor: Optional[str], limit: Optional[str]
) -> tuple[Optional[int], Optional[tuple[int, int]], int]:
    """``(revision, cursor key, limit)``; a value that does not parse is a 422."""
    rev = None
    if revision is not None:
        if len(revision) > 12 or not _digits(revision):
            raise _bad_request("invalid_revision")
        rev = int(revision)
    size = THEME_PAGE_DEFAULT
    if limit is not None:
        if len(limit) > 4 or not _digits(limit) or not 1 <= int(limit) <= THEME_PAGE_MAX:
            raise _bad_request("invalid_limit")
        size = int(limit)
    key = None
    if cursor is not None:
        key = decode_theme_cursor(cursor) if len(cursor) <= 64 else None
        if key is None:
            raise _bad_request("invalid_cursor")
    return rev, key, size


def encode_theme_cursor(key: tuple[int, int]) -> str:
    """Opaque to clients: ``(class rank, id)`` of the last member on a page."""
    raw = json.dumps([int(key[0]), int(key[1])], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_theme_cursor(cursor: str) -> Optional[tuple[int, int]]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value = json.loads(raw)
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    if (
        isinstance(value, list)
        and len(value) == 2
        and all(type(v) is int and v >= 0 for v in value)
    ):
        return int(value[0]), int(value[1])
    return None


def _snapshot_ids(value) -> Optional[list]:
    if not isinstance(value, list) or not all(type(v) is int for v in value):
        return None
    return value


def parse_theme_snapshot(raw, *, container_id: int, revision: int) -> Optional[dict]:
    """The snapshot stored for ``(container_id, revision)``, or None.

    None for anything a reader cannot trust: absent, undecodable, a different
    container or revision than the key promised, or a field of the wrong
    shape. None is never an empty page — the route answers "building".
    """
    if raw is None:
        return None
    try:
        snap = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (UnicodeDecodeError, ValueError, TypeError):
        return None
    if not isinstance(snap, dict):
        return None
    if snap.get("container_id") != container_id or snap.get("revision") != revision:
        return None
    shown = _snapshot_ids(snap.get("shown_ids"))
    withheld = snap.get("withheld")
    if shown is None or len(set(shown)) != len(shown) or not isinstance(withheld, dict):
        return None
    if any(_snapshot_ids(v) is None for v in withheld.values()):
        return None
    for count in ("shown_count", "eligible_count"):
        if type(snap.get(count)) is not int:
            return None
    if snap["shown_count"] != len(shown) or type(snap.get("inventory_complete")) is not bool:
        return None
    return snap


async def _read_theme_snapshot(container_id: int, revision: int) -> Optional[dict]:
    """GET the producer's key through the bounded shared client. Fails CLOSED."""
    from app.tasks.theme_assembly import snapshot_key
    from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

    key = snapshot_key(container_id, revision)
    try:
        client = await get_shared_async_redis()
        res = await bounded_redis_call(lambda: client.get(key))
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — unreadable is absent: "building", never empty
        logger.warning("theme collection: snapshot read failed (container %s)", container_id,
                       exc_info=True)
        return None
    if not res.is_ok:
        return None
    snap = parse_theme_snapshot(res.value, container_id=container_id, revision=revision)
    if snap is None and res.value is not None:
        logger.warning("theme collection: snapshot %s refused as malformed", key)
    return snap


def _theme_rank(member_class: Optional[str], defn=None) -> int:
    from app.tasks.theme_assembly import CLASS_RANK
    from app.utils.theme_definitions import theme_class_rank

    if defn is not None:
        return theme_class_rank(defn, member_class)
    return CLASS_RANK.get(member_class, max(CLASS_RANK.values()) + 1)


def _theme_order_classes(present: set, defn=None) -> list:
    """Sections in the snapshot's page order, so a page reads top to bottom in
    cursor order; ``unclassified`` last, as everywhere else."""
    named = sorted(present - {CLASS_UNCLASSIFIED}, key=lambda c: (_theme_rank(c, defn), c))
    return named + ([CLASS_UNCLASSIFIED] if CLASS_UNCLASSIFIED in present else [])


def theme_page_window(
    shown_ids: list,
    classes: dict,
    *,
    cursor_key: Optional[tuple[int, int]],
    limit: int,
    defn=None,
) -> Optional[tuple[list, Optional[tuple[int, int]]]]:
    """``(page ids, next cursor key)``, or None when the snapshot disagrees with
    the membership it was built from (an id with no edge, or out of order).

    Pure. ``classes`` is ``{member id: edge class}`` from the same published
    read that named the revision.
    """
    if any(i not in classes for i in shown_ids):
        return None
    keys = [(_theme_rank(classes[i], defn), i) for i in shown_ids]
    if any(a >= b for a, b in zip(keys, keys[1:])):
        return None
    start = bisect.bisect_right(keys, cursor_key) if cursor_key is not None else 0
    end = start + limit
    page = list(shown_ids[start:end])
    return page, (keys[end - 1] if end < len(keys) else None)


async def _serve_theme_page(
    db: AsyncSession,
    published,
    edition: dict,
    *,
    revision: Optional[str],
    cursor: Optional[str],
    limit: Optional[str],
):
    from app.utils.theme_definitions import get_theme_definition

    requested, cursor_key, size = _parse_theme_params(revision, cursor, limit)
    live = int(published.revision)
    revision_moved = requested is not None and requested != live
    if revision_moved:
        cursor_key = None  # a cursor is a position in ITS revision, not this one

    snap = await _read_theme_snapshot(int(published.container_id), live)
    if snap is None:
        return _not_ready_response("building")

    defn = get_theme_definition(getattr(published, "slug", None))
    own = [
        m for m in published.members
        if m.get("container_id") == published.container_id and m.get("type") == MEMBER_MARKET
    ]
    by_id = {int(m["id"]): m for m in own}
    window = theme_page_window(
        snap["shown_ids"],
        {i: m.get("class") for i, m in by_id.items()},
        cursor_key=cursor_key,
        limit=size,
        defn=defn,
    )
    if window is None:
        logger.warning(
            "theme collection: snapshot for container %s at revision %s disagrees with "
            "its membership; served as building", published.container_id, live,
        )
        return _not_ready_response("building")
    page_ids, next_key = window

    head = (
        await db.execute(
            text(
                "SELECT id, kind, name, slug, category, status, "
                "       window_start, window_end, parent_container_id "
                "FROM containers WHERE id = :id"
            ),
            {"id": published.container_id},
        )
    ).fetchone()
    market_cards, market_event_ids, market_failed = await _hydrate_market_cards(db, page_ids)
    sections, withheld = present_sections(
        [by_id[i] for i in page_ids],
        event_cards={},
        market_cards=market_cards,
        market_event_ids=market_event_ids,
        failed=market_failed,
        order_classes=lambda present: _theme_order_classes(present, defn),
        unclassified=CLASS_UNCLASSIFIED,
    )
    theme_result = {
        **_state_payload(published, edition),
        "container": _container_header(head) if head is not None else None,
        "children": [],
        "sections": sections,
        # This page's cards; the collection's total is `counts.shown_count`.
        "member_count": sum(s["count"] for s in sections),
        "withheld": withheld,
        "withheld_count": len(withheld),
        "assembled": bool(own),
        "known_classes": sorted(EDGE_CLASSES - SECTION_CLASSES),
        "revision_moved": revision_moved,
        # From the snapshot, so identical on every page of one revision.
        "counts": {
            "shown_count": snap["shown_count"],
            "eligible_count": snap["eligible_count"],
            "withheld_count": {r: len(ids) for r, ids in sorted(snap["withheld"].items())},
            "inventory_complete": snap["inventory_complete"],
        },
        "page": {
            "limit": size,
            "next_cursor": encode_theme_cursor(next_key) if next_key is not None else None,
        },
    }
    if cursor is None and published.state == READ_PUBLISHED:
        from app.utils.roundup_containers import select_more_sets

        theme_header = theme_result["container"]
        more_sets = await select_more_sets(
            db,
            exclude_slugs={published.slug},
            current_slug=published.slug,
            current_category=(theme_header or {}).get("category") if isinstance(theme_header, dict) else None,
        )
        if more_sets:
            theme_result["more_sets"] = more_sets
    return theme_result
