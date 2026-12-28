"""
League context service — provides per-team championship probabilities
for any configured league.

Caches computed context in Redis (5-min TTL) so event detail pages
can cheaply look up "this team is 65% to make playoffs, 12% to win
the championship" without recomputing the full grid.

Usage:
    from app.services.league_context import get_league_context, get_team_context

    # Get all teams in a league
    ctx = await get_league_context("nba", db)

    # Get context for a specific team (by name)
    team = await get_team_context("Boston Celtics", "basketball_nba", db)
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.league_configs import (
    LEAGUE_CONFIGS,
    get_league_for_sport_key,
    LEAGUE_TO_SPORT,
)
from app.utils.name_normalization import normalize_name

logger = logging.getLogger(__name__)

LEAGUE_CONTEXT_TTL = 300  # 5 minutes
LEAGUE_CONTEXT_WARM_TTL = 3900  # 65 minutes (exceeds hourly precompute beat)
LEAGUE_CONTEXT_MEMO_TTL = 60.0  # In-process positive memo (per DB bind)
LEAGUE_CONTEXT_MEMO_MISS_TTL = 30.0  # In-process empty/miss memo (per DB bind)

_LEAGUE_CONTEXT_MEMO: dict[tuple[int, str], tuple[float, Optional["LeagueContext"]]] = {}
_LEAGUE_CONTEXT_MEMO_FROM_STALE: set[tuple[int, str]] = set()
_INFLIGHT_LEAGUE_CONTEXT: dict[tuple[int, str], asyncio.Task] = {}
_BG_REFRESH_TASKS: dict[str, asyncio.Task] = {}


def _reset_league_context_cache_for_tests() -> None:
    """Clear in-process memo and single-flight registries (tests only)."""
    _LEAGUE_CONTEXT_MEMO.clear()
    _LEAGUE_CONTEXT_MEMO_FROM_STALE.clear()
    _INFLIGHT_LEAGUE_CONTEXT.clear()
    for task in list(_BG_REFRESH_TASKS.values()):
        if not task.done():
            task.cancel()
    _BG_REFRESH_TASKS.clear()


def _refresh_memo_entries_for_slug(league_slug: str, ctx: "LeagueContext") -> None:
    """Update every in-process memo entry for ``league_slug`` after a fresh build."""
    expires_at = time.monotonic() + LEAGUE_CONTEXT_MEMO_TTL
    for key in list(_LEAGUE_CONTEXT_MEMO):
        if key[1] == league_slug:
            _LEAGUE_CONTEXT_MEMO[key] = (expires_at, ctx)
            _LEAGUE_CONTEXT_MEMO_FROM_STALE.discard(key)


def _schedule_league_context_refresh(league_slug: str) -> None:
    """Refresh ``league_context`` in the background after serving from ``:stale``."""
    existing = _BG_REFRESH_TASKS.get(league_slug)
    if existing is not None and not existing.done():
        return

    async def _run() -> None:
        from app.services.database import async_session_maker
        from app.tasks.redis_state import get_redis_client

        try:
            async with async_session_maker() as refresh_db:
                ctx = await _compute_league_context(league_slug, refresh_db)
            if ctx is not None:
                payload = ctx.to_json()
                cache_key = f"bainluck:league_context:{league_slug}"

                def _write() -> None:
                    get_redis_client(fast_fail=True).setex(
                        cache_key, LEAGUE_CONTEXT_TTL, payload
                    )

                try:
                    await asyncio.to_thread(_write)
                except Exception:
                    logger.debug(
                        "league_context background refresh Redis write skipped slug=%s",
                        league_slug,
                    )
                _refresh_memo_entries_for_slug(league_slug, ctx)
        except Exception:
            logger.debug(
                "league_context background refresh failed slug=%s",
                league_slug,
                exc_info=True,
            )
        finally:
            _BG_REFRESH_TASKS.pop(league_slug, None)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _BG_REFRESH_TASKS[league_slug] = loop.create_task(_run())


@dataclass
class TeamLeagueContext:
    """What we know about a team's season outlook, from grid data."""

    team_name: str
    team_id: Optional[int] = None
    # #7798 — the grid has already decided the club's compact label and crest
    # (`Leeds United` is "LEE", with a badge). Carried rather than re-derived,
    # because the consumer that re-derived them served "United" and a null
    # logo. Both default to None so a cache entry written before this field
    # existed still decodes; `from_json`'s caller swallows a decode failure and
    # recomputes, so the reverse direction is safe too.
    short_name: Optional[str] = None
    logo_url: Optional[str] = None
    league_slug: str = ""
    conference: Optional[str] = None
    record: Optional[str] = None
    # Dynamic cells — keyed by GridColumn.key, varies per league
    cells: dict[str, float] = field(default_factory=dict)
    changes_24h: dict[str, float] = field(default_factory=dict)
    # #8691 — the grid cell's declared ``state`` (live / won / eliminated /
    # missing / unavailable), keyed like ``cells``. A graded cell carries a
    # RESULT and ``merged_probability: null``, so ``cells`` alone cannot tell
    # "clinched" from "no price": the iPhone Championship Path drew the
    # Dodgers' two clinched rungs as ``<1%``. Defaults empty so a cache entry
    # written before this field existed still decodes.
    states: dict[str, str] = field(default_factory=dict)
    column_labels: dict[str, str] = field(default_factory=dict)
    sources_available: list[str] = field(default_factory=list)


@dataclass
class LeagueContext:
    """Full league state: all teams + their season outlook."""

    league_slug: str = ""
    league_name: str = ""
    sport_group: str = ""
    teams: dict[str, TeamLeagueContext] = field(default_factory=dict)
    columns: list[dict] = field(default_factory=list)  # [{key, label}]
    last_computed: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str) -> "LeagueContext":
        data = json.loads(raw)
        teams = {}
        for name, tdata in data.get("teams", {}).items():
            teams[name] = TeamLeagueContext(**tdata)
        data["teams"] = teams
        return cls(**data)


def build_league_context_from_grid(
    league_slug: str,
    grid_data: Optional[Mapping[str, Any]],
) -> Optional[LeagueContext]:
    """Convert an already-built playoff grid payload into ``LeagueContext`` (pure/no DB)."""
    config = LEAGUE_CONFIGS.get(league_slug)
    if not config or not grid_data:
        return None

    # Build column metadata
    columns = [{"key": c.key, "label": c.label} for c in config.columns]
    column_labels = {c.key: c.label for c in config.columns}

    # Extract team data from grid response
    # Grid response format varies: golf uses "teams" with "cells",
    # team sports use "teams" with "stages"
    teams_data = list(grid_data.get("teams") or [])
    if not teams_data:
        # Try grouped_teams (conference split)
        grouped = grid_data.get("grouped_teams") or {}
        if isinstance(grouped, dict):
            for group_teams in grouped.values():
                if group_teams:
                    teams_data.extend(group_teams)

    teams: dict[str, TeamLeagueContext] = {}
    for team in teams_data:
        if not isinstance(team, Mapping):
            continue
        name = team.get("name", "")
        if not name:
            continue

        norm_name = normalize_name(name)
        cells: dict[str, float] = {}
        changes: dict[str, float] = {}
        states: dict[str, str] = {}
        sources: set[str] = set()

        # Golf format: team["cells"] = {col_key: {merged_probability, sources, trend_24h}}
        if "cells" in team and isinstance(team["cells"], Mapping):
            for col_key, cell_data in team["cells"].items():
                if isinstance(cell_data, Mapping):
                    prob = cell_data.get("merged_probability")
                    if prob is not None:
                        cells[col_key] = prob
                    trend = cell_data.get("trend_24h")
                    if trend is not None:
                        changes[col_key] = trend
                    state = cell_data.get("state")
                    if isinstance(state, str) and state:
                        states[col_key] = state
                    for s in cell_data.get("sources") or ():
                        if isinstance(s, Mapping):
                            sources.add(s.get("source", ""))

        # Team sports format: team["stages"] = [{key, label, probability, trend_24h, sources}]
        elif "stages" in team and isinstance(team["stages"], (list, tuple)):
            for stage in team["stages"]:
                if not isinstance(stage, Mapping):
                    continue
                col_key = stage.get("key", "")
                prob = stage.get("probability")
                if prob is not None:
                    cells[col_key] = prob
                trend = stage.get("trend_24h")
                if trend is not None:
                    changes[col_key] = trend
                state = stage.get("state")
                if isinstance(state, str) and state:
                    states[col_key] = state
                for s in stage.get("sources") or ():
                    if isinstance(s, Mapping):
                        sources.add(s.get("source", ""))

        if not cells:
            continue

        teams[norm_name] = TeamLeagueContext(
            team_name=name,
            team_id=team.get("team_id"),
            short_name=team.get("short_name"),
            logo_url=team.get("logo_url"),
            league_slug=league_slug,
            conference=team.get("conference"),
            record=team.get("record"),
            cells=cells,
            changes_24h=changes,
            states=states,
            column_labels=column_labels,
            sources_available=sorted(s for s in sources if s),
        )

    sport_group = LEAGUE_TO_SPORT.get(league_slug, "")

    return LeagueContext(
        league_slug=league_slug,
        league_name=config.name,
        sport_group=sport_group,
        teams=teams,
        columns=columns,
        last_computed=datetime.now(timezone.utc).isoformat(),
    )


def write_league_context_from_grid_sync(
    rc: Any,
    league_slug: str,
    grid_data: Optional[Mapping[str, Any]],
    *,
    ttl: int = LEAGUE_CONTEXT_WARM_TTL,
) -> bool:
    """Persist ``bainluck:league_context:{slug}`` in Redis from an already-built grid (#13650)."""
    ctx = build_league_context_from_grid(league_slug, grid_data)
    if ctx is None or rc is None or not hasattr(rc, "setex"):
        return False
    try:
        rc.setex(f"bainluck:league_context:{league_slug}", int(ttl), ctx.to_json())
        return True
    except Exception:
        return False


async def _compute_league_context(
    league_slug: str,
    db: AsyncSession,
) -> Optional[LeagueContext]:
    """Compute league context by calling the grid builder internally."""
    config = LEAGUE_CONFIGS.get(league_slug)
    if not config:
        return None

    # Import here to avoid circular imports.
    #
    # LAT-P128: this is the CACHED wrapper, not the raw builder. The three
    # arguments below are exactly `get_playoff_grid_cached`'s `cache_eligible`
    # set (`not debug and hours is None and top == 10`), so this call has
    # always been eligible to read the Redis key that the hourly grid warm
    # (#901) keeps populated — it just called past it into a full rebuild, on
    # every miss of league_context's own 300 s key.
    #
    # Measured on production, one sequence, three requests back to back
    # (2026-08-29T14:56:57Z). The key was warm on BOTH sides of the 21-second
    # read:
    #
    #   GET /api/playoffs/bundesliga              200   0.356 s  wall=20.7  q=0
    #   GET /api/events/14970280/related-futures  200  21.678 s  wall=21418 q=23
    #   GET /api/playoffs/bundesliga              200   0.329 s  wall=22.2  q=0
    #
    # q=23 cold vs q=14 warm; the difference of 9 is exactly the grid's own
    # query count when it rebuilds.
    #
    # The wrapper is strictly safer than the raw builder here, not merely
    # faster: it adds the 25 s wall and the labelled last-good fallback that
    # this path never had, and on a genuine miss it also REFILLS the shared
    # key, so an event page can no longer rebuild a grid without leaving the
    # result where the grid page will find it.
    from app.routes.playoffs import get_playoff_grid_cached

    try:
        # Call the grid endpoint function directly (not via HTTP)
        grid_data = await get_playoff_grid_cached(
            league_slug=league_slug,
            hours=None,
            top=10,
            debug=False,
            db=db,
        )
    except Exception as e:
        # Load-bearing since LAT-P128, and `Exception` rather than a narrower
        # tuple on purpose: the wrapper answers a timeout-with-no-last-good with
        # `HTTPException(503)`, which is the honest answer for the grid PAGE and
        # must never become the event page's answer. `HTTPException` subclasses
        # `Exception`, so the 503 degrades to `league_context: null` here — the
        # same shape a caller already gets when the grid has no data — instead of
        # turning a degraded side-panel into a failed event page.
        logger.warning("Failed to compute league context for %s: %s", league_slug, e)
        return None

    return build_league_context_from_grid(league_slug, grid_data)


async def get_league_context(
    league_slug: str,
    db: AsyncSession,
) -> Optional[LeagueContext]:
    """Get cached league context, serving ``:stale`` immediately with SWR refresh."""
    from app.tasks.redis_state import get_redis_client
    from app.utils.unified_game_read import _session_bind_token

    cache_key = f"bainluck:league_context:{league_slug}"
    grid_key = f"bainluck:category:playoffs:{league_slug}"
    bind_token = _session_bind_token(db)
    memo_key = (bind_token, league_slug)
    now_mono = time.monotonic()

    if bind_token != 0:
        memo_entry = _LEAGUE_CONTEXT_MEMO.get(memo_key)
        if memo_entry is not None and now_mono < memo_entry[0]:
            if memo_key not in _LEAGUE_CONTEXT_MEMO_FROM_STALE:
                return memo_entry[1]
            # When the local memo came from a `:stale` mirror, check whether the
            # shared cache has been populated so we switch to fresh context at
            # once instead of serving stale data for the rest of the 60s memo TTL.
            try:
                def _read_shared_only() -> Optional[LeagueContext]:
                    cached = get_redis_client(fast_fail=True).get(cache_key)
                    if not cached:
                        return None
                    raw = cached.decode() if isinstance(cached, bytes) else cached
                    return LeagueContext.from_json(raw)

                refreshed_ctx = await asyncio.to_thread(_read_shared_only)
                if refreshed_ctx is not None:
                    _LEAGUE_CONTEXT_MEMO[memo_key] = (
                        time.monotonic() + LEAGUE_CONTEXT_MEMO_TTL,
                        refreshed_ctx,
                    )
                    _LEAGUE_CONTEXT_MEMO_FROM_STALE.discard(memo_key)
                    return refreshed_ctx
            except Exception:
                # Best-effort shared cache check during stale-memo serve; keep returning memoized context if Redis is unavailable.
                pass
            return memo_entry[1]

    served_from_stale = False
    try:
        def _read_cached_or_primary_grid() -> tuple[Optional[LeagueContext], bool]:
            r = get_redis_client(fast_fail=True)
            cached = r.get(cache_key)
            if cached:
                raw = cached.decode() if isinstance(cached, bytes) else cached
                return LeagueContext.from_json(raw), False
            for is_stale, candidate_key in ((False, grid_key), (True, f"{grid_key}:stale")):
                grid_raw = r.get(candidate_key)
                if not grid_raw:
                    continue
                grid_txt = grid_raw.decode() if isinstance(grid_raw, bytes) else str(grid_raw)
                grid_payload = json.loads(grid_txt)
                ctx_from_grid = _context_from_valid_grid_payload(league_slug, grid_payload)
                if ctx_from_grid is not None:
                    if not is_stale:
                        try:
                            if hasattr(r, "setex"):
                                r.setex(cache_key, LEAGUE_CONTEXT_TTL, ctx_from_grid.to_json())
                        except Exception:
                            # Derived context in memory stays valid even when best-effort Redis backfill fails.
                            logger.debug("league_context grid cache backfill skipped slug=%s", league_slug)
                    return ctx_from_grid, is_stale
            return None, False

        cached_ctx, served_from_stale = await asyncio.to_thread(_read_cached_or_primary_grid)
        if cached_ctx is not None:
            if bind_token != 0:
                _LEAGUE_CONTEXT_MEMO[memo_key] = (
                    time.monotonic() + LEAGUE_CONTEXT_MEMO_TTL,
                    cached_ctx,
                )
                if served_from_stale:
                    _LEAGUE_CONTEXT_MEMO_FROM_STALE.add(memo_key)
                else:
                    _LEAGUE_CONTEXT_MEMO_FROM_STALE.discard(memo_key)
            if served_from_stale:
                _schedule_league_context_refresh(league_slug)
            return cached_ctx
    except Exception:
        pass  # Redis unavailable — compute fresh

    if bind_token != 0:
        inflight = _INFLIGHT_LEAGUE_CONTEXT.get(memo_key)
        if inflight is not None and not inflight.done():
            return await asyncio.shield(inflight)

        async def _compute_and_store() -> Optional[LeagueContext]:
            try:
                computed = await _compute_league_context(league_slug, db)
                if computed is not None:
                    try:
                        payload = computed.to_json()
                        await asyncio.to_thread(
                            lambda: get_redis_client(fast_fail=True).setex(
                                cache_key, LEAGUE_CONTEXT_TTL, payload
                            )
                        )
                    except Exception:
                        pass  # Cache write failed — still return computed result
                ttl = LEAGUE_CONTEXT_MEMO_TTL if computed is not None else LEAGUE_CONTEXT_MEMO_MISS_TTL
                _LEAGUE_CONTEXT_MEMO[memo_key] = (time.monotonic() + ttl, computed)
                _LEAGUE_CONTEXT_MEMO_FROM_STALE.discard(memo_key)
                return computed
            finally:
                _INFLIGHT_LEAGUE_CONTEXT.pop(memo_key, None)

        task = asyncio.get_running_loop().create_task(_compute_and_store())
        _INFLIGHT_LEAGUE_CONTEXT[memo_key] = task
        return await asyncio.shield(task)

    ctx = await _compute_league_context(league_slug, db)
    if ctx:
        try:
            payload = ctx.to_json()
            await asyncio.to_thread(
                lambda: get_redis_client(fast_fail=True).setex(
                    cache_key, LEAGUE_CONTEXT_TTL, payload
                )
            )
        except Exception:
            pass  # Cache write failed — still return computed result

    return ctx


async def get_team_context(
    team_name: str,
    sport_key: str,
    db: AsyncSession,
) -> Optional[TeamLeagueContext]:
    """Get league context for a specific team by name + sport key.

    Resolves the sport_key to a league, then looks up the team
    in the cached league context.
    """
    config = get_league_for_sport_key(sport_key)
    if not config:
        return None

    ctx = await get_league_context(config.slug, db)
    if not ctx:
        return None

    # Try exact normalized name match first
    norm = normalize_name(team_name)
    if norm in ctx.teams:
        return ctx.teams[norm]

    # Fuzzy fallback: check if team_name is a substring of any cached name
    for cached_norm, team_ctx in ctx.teams.items():
        if norm in cached_norm or cached_norm in norm:
            return team_ctx

    return None


def _context_from_valid_grid_payload(
    league_slug: str, grid_payload: Any
) -> Optional[LeagueContext]:
    if not (
        isinstance(grid_payload, Mapping)
        and not grid_payload.get("error")
        and ("teams" in grid_payload or "grouped_teams" in grid_payload)
    ):
        return None
    from app.routes.playoffs import (
        _effective_grid_season,
        _grid_payload_matches_season,
    )

    config = LEAGUE_CONFIGS.get(league_slug)
    expected_season = _effective_grid_season(config)
    if not _grid_payload_matches_season(dict(grid_payload), expected_season):
        return None
    return build_league_context_from_grid(league_slug, grid_payload)


def read_cached_league_context(league_slug: str) -> Optional[LeagueContext]:
    """Read-only Redis lookup for ``LeagueContext`` (never triggers grid compute).

    If ``bainluck:league_context:{league_slug}`` is absent, derives context in
    memory from Redis-cached ``bainluck:category:playoffs:{league_slug}`` (or
    its ``:stale`` mirror) with zero DB queries and warms the context key.
    """
    from app.tasks.redis_state import get_redis_client

    cache_key = f"bainluck:league_context:{league_slug}"
    grid_key = f"bainluck:category:playoffs:{league_slug}"
    try:
        r = get_redis_client(fast_fail=True)
        cached = r.get(cache_key)
        if cached:
            raw = cached.decode() if isinstance(cached, bytes) else cached
            return LeagueContext.from_json(raw)

        for candidate_key in (grid_key, f"{grid_key}:stale"):
            grid_raw = r.get(candidate_key)
            if not grid_raw:
                continue
            grid_txt = grid_raw.decode() if isinstance(grid_raw, bytes) else str(grid_raw)
            grid_payload = json.loads(grid_txt)
            ctx = _context_from_valid_grid_payload(league_slug, grid_payload)
            if ctx is not None:
                try:
                    if hasattr(r, "setex"):
                        r.setex(cache_key, LEAGUE_CONTEXT_TTL, ctx.to_json())
                except Exception:
                    # Derived context in memory stays valid even when best-effort Redis backfill fails.
                    logger.debug("league_context cached grid backfill skipped slug=%s", league_slug)
                return ctx
    except Exception:
        return None
    return None


def _format_event_league_context(
    event,
    config,
    ctx: LeagueContext,
) -> Optional[dict]:
    """Match an event's home/away teams against a resolved ``LeagueContext``."""
    home_name = getattr(event, "home_team_name", None) or ""
    away_name = getattr(event, "away_team_name", None) or ""

    home_ctx = None
    away_ctx = None

    # #10889 — the grid row and the event share `teams.id`, so the id decides
    # first. Names are the fallback only: the event row says `St Louis Blues`
    # and the grid `St. Louis Blues`, which neither equals nor contains the
    # other once normalized, so the Blues column of Season outcomes went blank.
    home_id = getattr(event, "home_team_id", None)
    away_id = getattr(event, "away_team_id", None)
    for team_ctx in ctx.teams.values():
        if team_ctx.team_id is None:
            continue
        if not home_ctx and home_id is not None and team_ctx.team_id == home_id:
            home_ctx = team_ctx
        if not away_ctx and away_id is not None and team_ctx.team_id == away_id:
            away_ctx = team_ctx

    home_norm = normalize_name(home_name)
    away_norm = normalize_name(away_name)

    for cached_norm, team_ctx in ctx.teams.items():
        if not home_ctx and (
            home_norm == cached_norm or home_norm in cached_norm or cached_norm in home_norm
        ):
            home_ctx = team_ctx
        if not away_ctx and (
            away_norm == cached_norm or away_norm in cached_norm or cached_norm in away_norm
        ):
            away_ctx = team_ctx

    if not home_ctx and not away_ctx:
        return None

    sport_group = LEAGUE_TO_SPORT.get(config.slug, "")
    league_page_url = (
        f"/{sport_group}/{config.slug}" if sport_group else f"/playoffs/{config.slug}"
    )

    result = {
        "league_slug": config.slug,
        # STRIPPED — SCHEDULED, not yet executed. Queue 333, C272/B4 census (#1620).
        # The one field here with no retention argument at all: it is `config.name`, and
        # `league_slug` sits directly above it on the same object, so every client can
        # already resolve the display name from its own league config. It is redundancy
        # on the wire, not information — four months old (2026-04-14, `04899609`) with
        # zero client reads.
        # Old-build check RECORDED (Item 0's rule): iOS `leagueName` is `String?` —
        # OPTIONAL — so removal is decode-safe for shipped builds; the key simply stops
        # arriving. No crash.
        # NOT stripped here because a strip is Red and this one has THREE producers
        # (`events.py:7866`, `playoffs.py:4073`, and here) plus two typed clients, and it
        # moves the typecheck baseline, which the CI ratchet fails on in both directions
        # (gotcha #10). Scheduled deliberately rather than taken opportunistically.
        "league_name": config.name,
        "columns": ctx.columns,
        "league_page_url": league_page_url,
    }

    if home_ctx:
        result["home_team"] = {
            "cells": home_ctx.cells,
            "changes_24h": home_ctx.changes_24h,
            "states": home_ctx.states,
            "record": home_ctx.record,
            "conference": home_ctx.conference,
            "sources_available": home_ctx.sources_available,
            # #7798 — identity, not just probabilities. The one consumer of
            # this dict was minting its own label and serving null for these.
            "team_id": home_ctx.team_id,
            "short_name": home_ctx.short_name,
            "logo_url": home_ctx.logo_url,
        }
    if away_ctx:
        result["away_team"] = {
            "cells": away_ctx.cells,
            "changes_24h": away_ctx.changes_24h,
            "states": away_ctx.states,
            "record": away_ctx.record,
            "conference": away_ctx.conference,
            "sources_available": away_ctx.sources_available,
            "team_id": away_ctx.team_id,
            "short_name": away_ctx.short_name,
            "logo_url": away_ctx.logo_url,
        }

    return result


def enrich_event_with_cached_context(
    event,
    sport_key: Optional[str],
) -> Optional[dict]:
    """Return cached league context for an event with zero DB queries (#13650)."""
    if not sport_key:
        return None
    config = get_league_for_sport_key(sport_key)
    if not config:
        return None
    ctx = read_cached_league_context(config.slug)
    if not ctx:
        return None
    return _format_event_league_context(event, config, ctx)


async def enrich_event_with_context(
    event,
    db: AsyncSession,
) -> Optional[dict]:
    """Add league context to an event for the API response.

    Returns a dict with league_context data for both teams,
    or None if the event's sport doesn't have a league config.
    """
    # Resolve event's sport to a league without issuing an extra query when
    # `event.sport` is already eager-loaded (e.g. `_build_related_futures`).
    sport_key = None
    try:
        sport_loaded = "sport" not in sa_inspect(event).unloaded
    except Exception:
        sport_loaded = True
    if sport_loaded:
        loaded_sport = getattr(event, "sport", None)
        sport_key = getattr(loaded_sport, "key", None)
    if not sport_key and getattr(event, "sport_id", None):
        from app.models import Sport
        from sqlalchemy import select
        sport_result = await db.execute(
            select(Sport.key).where(Sport.id == event.sport_id)
        )
        sport_key = sport_result.scalar()

    if not sport_key:
        return None

    config = get_league_for_sport_key(sport_key)
    if not config:
        return None

    ctx = await get_league_context(config.slug, db)
    if not ctx:
        return None

    return _format_event_league_context(event, config, ctx)
