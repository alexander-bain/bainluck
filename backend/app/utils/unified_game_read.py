"""Shared canonical game-chance read: one twin fold and one sportsbook read (#13508 / #13502).

Every endpoint that serves a game's win probabilities, source mark, or sportsbook
count MUST call :func:`load_unified_game_reads` (and, where formatting a card/brief,
:func:`resolve_unified_card_chance`) rather than running its own partial fold or
``OddsSnapshot`` query. A standing CI guard enforces that no mounted game-chance
endpoint bypasses this module.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import logging
import os
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, select, union
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import contains_eager

from app.models.models import Event, OddsSnapshot, Sport
from app.utils.draw_priced_winner import (
    printable_away,
    rendered_three_way_percents,
    resolve_three_way_probabilities,
    sport_prices_a_draw,
)
from app.utils.graded_card import rendered_duel_percents
from app.utils.event_completion import RETIRED_STATUSES
from app.utils.event_twin_fold import (
    _REVERSED_SAME_DAY_ANCHORED_CLAIM_LEAGUES,
    FoldResult,
    _group_is_id_anchored,
    fold_twin_events,
)
from app.utils.hero_probability import resolve_hero
from app.utils.kalshi_occurrence_start import loaded_sport_key
from app.utils.odds_filtering import filter_stale_bookmaker_snapshots
from app.utils.odds_math import aggregate_bookmaker_odds, detect_reversed_bookmakers
from app.utils import proven_duplicates as _pd_mod
from app.utils import serve_fold_absorbed as _serve_fold_mod
from app.utils.settled_hero import is_finished_status, settled_current_chance
from app.utils.source_mark import headline_source_marks, no_source_mark

logger = logging.getLogger(__name__)

# Canonical census registry: every mounted non-admin GET route returning game
# win chances must route through `load_unified_game_reads` (verified by
# `tests/test_unified_game_chance_registry_13508.py`).
UNIFIED_GAME_CHANCE_ADDRESSES: dict[str, tuple[str, ...]] = {
    "GET /api/events/{event_id}": ("app.routes.events", "get_event"),
    "GET /api/events": ("app.routes.events", "list_events"),
    "GET /api/events/search": ("app.routes.events", "search_events"),
    "GET /api/events/live": ("app.routes.events", "list_live_events"),
    "GET /api/events/highlights": ("app.routes.events", "get_highlights"),
    "GET /api/events/pulse-rankings": ("app.routes.events", "get_ei_rankings"),
    "GET /api/events/ei-rankings": ("app.routes.events", "get_ei_rankings"),
    "GET /api/events/faceted": ("app.routes.events", "faceted_search"),
    "GET /api/leagues/{sport_key}": ("app.routes.league_futures", "build_league"),
    "GET /api/feed": ("app.routes.feed", "_score_events"),
    "GET /api/feed/price-cards": ("app.routes.feed_prices", "_event_cards"),
    "GET /api/teams/{identifier}": ("app.routes.teams", "_folded_briefs"),
    "GET /api/containers/{slug}": ("app.routes.containers", "_assemble_event_cards"),
    "GET /api/containers/{slug}/preview": ("app.routes.containers", "_assemble_event_cards"),
    "GET /api/tournaments/{slug}": ("app.routes.tournaments", "_load_blends"),
    "GET /api/tournaments/by-event/{event_id}": ("app.routes.tournaments", "_load_blends"),
    "GET /api/march-madness/mens": ("app.routes.march_madness", "_process_bracket"),
    "GET /api/march-madness/womens": ("app.routes.march_madness", "_process_bracket"),
}

# Routes that touch Event objects without serving game win chances, or share the
# underlying event-page fold directly (SSE stream).
UNIFIED_GAME_CHANCE_EXEMPTIONS: dict[str, str] = {
    "GET /api/events/typeahead": "name/status autocomplete only; no chance fields",
    "GET /api/events/search-suggestions": "tag/team autocomplete suggestions only",
    "GET /api/events/{event_id}/debug": "diagnostic snapshot inspector dumping raw rows",
    "GET /api/events/{event_id}/stream": "SSE delta stream; already shares serve_fold_absorbed_rows + folded_series_event_ids",
    "GET /api/events/{event_id}/history": "time-series chart endpoint; uses folded_series_event_ids + serve_fold_absorbed_rows",
    "GET /api/events/{event_id}/props": "player prop markets endpoint",
    "GET /api/events/{event_id}/publications": "publication audit endpoint using serve_fold_absorbed_rows",
    "GET /api/events/{event_id}/injuries": "injury report only",
    "GET /api/events/{event_id}/related": "related futures/news links only",
    "GET /api/events/live-odds/{sport_key}": "raw Odds API diagnostic passthrough",
    "GET /api/events/sports/list": "sport catalog metadata only",
    "GET /api/events/teams/search": "team search metadata only",
    "GET /api/futures/{market_id}/related-events": "emits fixtures/scores/linked_teams only; zero probability fields",
}


@dataclass
class UnifiedGameRead:
    """Folded sources, absorbed IDs, and aggregated sportsbook state for one event."""

    event: Any
    folded_sources: dict | None
    folded_opening: tuple[Any, Any] | None
    blend_view: _pd_mod.FoldedBlendView
    blend_fold_revision: dict[str, int] | None = None
    absorbed_rows: list[Any] = field(default_factory=list)
    absorbed_ids: tuple[int, ...] = ()
    latest_raw_snapshots: list[Any] = field(default_factory=list)
    latest_snapshots: list[Any] = field(default_factory=list)
    odds_data: dict[str, Any] | None = None
    three_way_books: tuple[float, float] | None = None
    bookmaker_count: int = 0


@dataclass
class UnifiedGameReadBatch:
    """Batch output from :func:`load_unified_game_reads`."""

    events: list[Any]
    by_id: dict[int, UnifiedGameRead]
    fold_result: FoldResult
    folded_card_map: dict[int, _pd_mod.FoldedCardNumbers]
    odds_map: dict[int, dict[str, Any]]
    complete: bool = True
    odds_complete: bool = True
    odds_resolved: bool = False


@dataclass(frozen=True)
class UnifiedCardChance:
    """Resolved win probabilities, rendered percents, source marks, and book count."""

    home_probability: float | None
    away_probability: float | None
    draw_probability: float | None
    home_rendered_percent: int | None
    away_rendered_percent: int | None
    draw_rendered_percent: int | None
    source_mark: dict
    away_source_mark: dict
    hero: Any | None
    effective_hero: Any | None
    hero_source_inputs: list[tuple[str, float]]
    hero_source_method: list[str]
    bookmaker_count: int


def _is_sqlite_session(db: Any) -> bool:
    """Return True only when backed by a concrete SQLite SQLAlchemy dialect."""
    for candidate in (
        db,
        getattr(db, "_session", None),
        getattr(db, "base", None),
        getattr(db, "sync_session", None),
    ):
        bind = getattr(candidate, "bind", None) if candidate is not None else None
        dialect = getattr(bind, "dialect", None)
        if getattr(dialect, "name", None) == "sqlite":
            return True
    return False


def _is_postgres_session(db: Any) -> bool:
    """Return True only when ``db`` is backed by an active PostgreSQL dialect."""
    if not isinstance(db, AsyncSession):
        return False
    for candidate in (
        db,
        getattr(db, "_session", None),
        getattr(db, "base", None),
        getattr(db, "sync_session", None),
    ):
        bind = getattr(candidate, "bind", None) if candidate is not None else None
        dialect = getattr(bind, "dialect", None)
        if getattr(dialect, "name", None) == "postgresql":
            return True
    return False


def _savepoint_ctx(db: Any, *, fault_tolerant: bool):
    """Wrap fault-tolerant Postgres reads in a SAVEPOINT so caught errors do not
    leave the caller's outer transaction aborted (``sqlalche.me/e/20/8s2b``).
    """
    if fault_tolerant and _is_postgres_session(db):
        return db.begin_nested()
    return nullcontext()


def resolve_postgres_async_engine(db: Any) -> AsyncEngine | None:
    """Return the PostgreSQL ``AsyncEngine`` backing ``db``, or ``None``."""
    if not _is_postgres_session(db):
        return None
    bind = getattr(db, "bind", None)
    if isinstance(bind, AsyncEngine):
        return bind
    sync_bind = getattr(getattr(db, "sync_session", None), "bind", None)
    if sync_bind is None:
        return None
    try:
        from app.services.database import engine as _app_engine

        if getattr(_app_engine, "sync_engine", None) is sync_bind:
            return _app_engine
    except Exception:
        logger.debug("resolve_postgres_async_engine: fallback engine lookup failed", exc_info=True)
    return None


def parallel_pool_headroom_ok(
    async_engine: Any, *, needed: int = 1, reserve: int = 3
) -> bool:
    """True when ``async_engine`` has enough base-pool capacity for ``needed``
    extra short-lived sessions without dipping into overflow."""
    if async_engine is None or needed <= 0:
        return False
    pool = getattr(async_engine, "pool", None)
    checkedout_fn = getattr(pool, "checkedout", None)
    size_fn = getattr(pool, "size", None)
    if not (callable(checkedout_fn) and callable(size_fn)):
        return False
    try:
        checkedout = int(checkedout_fn())
        pool_size = int(size_fn())
    except Exception:
        return False
    ceiling = max(0, pool_size - reserve)
    return checkedout + needed <= ceiling


# ── Non-live per-event L1 + Redis L2 latest-odds snapshot cache (#13573) ──────
#
# Caching sits inside ``load_unified_game_reads(..., include_odds=True)``, so it
# covers every default multi-event PostgreSQL caller (`GET /api/feed`, search,
# events list/live/highlights/rankings, leagues, teams, containers, tournaments,
# March Madness, and `/api/feed/price-cards`) running `WITH RECURSIVE
# odds_bookmakers`. Finished events' sportsbook consensus rarely moves and
# scheduled games (>2m before start) poll every 2-60m and bump
# ``win_probability_sources["betting"]`` / ``opening_*`` whenever consensus
# changes. Caching ONLY non-live owner events (never live, starting-soon <=2m,
# absorbed twins, custom query functions, or single-event `/api/events/{id}`)
# cuts the cold candidate pool while keeping live/detail truth 100% direct.

UNIFIED_ODDS_SNAPSHOT_CACHE_ENV = "UNIFIED_ODDS_SNAPSHOT_CACHE_ENABLED"
UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV = "UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENABLED"
UNIFIED_ODDS_PARALLEL_CHUNKS_ENV = "UNIFIED_ODDS_PARALLEL_CHUNKS_ENABLED"
UNIFIED_ODDS_CACHE_TTL_FINISHED_SECONDS = 6 * 3600
UNIFIED_ODDS_CACHE_TTL_SCHEDULED_SECONDS = 120
_UNIFIED_ODDS_SCHEDULED_CUTOFF_SECONDS = 120
_UNIFIED_ODDS_L1_MAX_ENTRIES = 1024
_UNIFIED_ODDS_L2_PREFIX = "ugr_odds:v1"

_ENGINE_NS_LOCK = threading.Lock()
_ENGINE_NS_COUNTER = itertools.count(1)
_ENGINE_NS_IDS: weakref.WeakKeyDictionary[Any, int] = weakref.WeakKeyDictionary()

_ugr_l1_lock = threading.Lock()
_ugr_l1_cache: OrderedDict[tuple[int, int, str, str], tuple[float, list[Any]]] = OrderedDict()


def clear_unified_odds_snapshot_cache() -> None:
    """Clear the process-local unified odds snapshot cache (tests)."""
    with _ugr_l1_lock:
        _ugr_l1_cache.clear()


# ── Finished-event L1 + Redis L2 external-twin ID cache (#13573) ───────────────

UNIFIED_EXTERNAL_TWINS_CACHE_ENV = "UNIFIED_EXTERNAL_TWINS_CACHE_ENABLED"
UNIFIED_EXTERNAL_TWINS_CACHE_SHARED_ENV = "UNIFIED_EXTERNAL_TWINS_CACHE_SHARED_ENABLED"
UNIFIED_EXTERNAL_TWINS_TTL_SECONDS = 1800
_UNIFIED_EXTERNAL_TWINS_FINISHED_AGE = timedelta(hours=2)
_UNIFIED_EXTERNAL_TWINS_L1_MAX_ENTRIES = 2048
_UNIFIED_EXTERNAL_TWINS_L2_PREFIX = "ugr_ext:v1"

_ugr_ext_l1_lock = threading.Lock()
_ugr_ext_l1_cache: OrderedDict[tuple[int, int, str], tuple[float, list[int]]] = OrderedDict()


def clear_unified_external_twins_cache() -> None:
    """Clear the process-local finished-event external-twin ID cache (tests)."""
    with _ugr_ext_l1_lock:
        _ugr_ext_l1_cache.clear()


def unified_external_twins_cache_enabled() -> bool:
    """Rollback kill-switch for finished-event external-twin ID caching. Defaults ON."""
    return _env_flag_enabled(UNIFIED_EXTERNAL_TWINS_CACHE_ENV)


def unified_external_twins_cache_shared_enabled() -> bool:
    """Rollback switch for Redis L2 external-twin cache. Defaults ON outside pytest."""
    raw = os.environ.get(UNIFIED_EXTERNAL_TWINS_CACHE_SHARED_ENV)
    if raw is None:
        return "PYTEST_CURRENT_TEST" not in os.environ
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _env_flag_enabled(name: str) -> bool:
    raw = os.environ.get(name, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def unified_odds_snapshot_cache_enabled() -> bool:
    """Rollback kill-switch for non-live unified odds caching. Defaults ON."""
    return _env_flag_enabled(UNIFIED_ODDS_SNAPSHOT_CACHE_ENV)


def unified_odds_parallel_chunks_enabled() -> bool:
    """Rollback kill-switch for parallel cold odds snapshot chunks. Defaults ON."""
    return _env_flag_enabled(UNIFIED_ODDS_PARALLEL_CHUNKS_ENV)


def unified_odds_snapshot_cache_shared_enabled() -> bool:
    """Rollback switch for the Redis L2 tier. Defaults ON outside pytest."""
    raw = os.environ.get(UNIFIED_ODDS_SNAPSHOT_CACHE_SHARED_ENV)
    if raw is None:
        return "PYTEST_CURRENT_TEST" not in os.environ
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _session_bind_token(db: Any) -> int:
    """Stable per-Engine token that cannot suffer ``id()`` address reuse across tests."""
    if not isinstance(db, AsyncSession):
        return 0
    try:
        bind = db.get_bind()
    except Exception:
        return 0
    target = getattr(bind, "engine", bind)
    if target is None:
        return 0
    try:
        with _ENGINE_NS_LOCK:
            token = _ENGINE_NS_IDS.get(target)
            if token is None:
                token = next(_ENGINE_NS_COUNTER)
                _ENGINE_NS_IDS[target] = token
            return token
    except TypeError:
        return id(target)


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _iso_or_none(value: Any) -> str | None:
    if not isinstance(value, datetime):
        return None
    dt_utc = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt_utc.isoformat()


def _parse_iso_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@dataclass(frozen=True, slots=True)
class _CachedOddsSnapshot:
    """Session-detached copy of one ``OddsSnapshot`` row for L1/L2 caching."""

    id: int | None
    event_id: int
    captured_at: datetime
    bookmaker: str
    home_moneyline: int | None = None
    away_moneyline: int | None = None
    home_spread: float | None = None
    home_spread_odds: int | None = None
    away_spread_odds: int | None = None
    over_under: float | None = None
    over_odds: int | None = None
    under_odds: int | None = None
    home_win_probability: float | None = None
    away_win_probability: float | None = None
    projected_home_score: float | None = None
    projected_away_score: float | None = None
    reading_count: int = 1
    valid_until: datetime | None = None

    @classmethod
    def from_orm(cls, row: Any) -> _CachedOddsSnapshot:
        captured = getattr(row, "captured_at")
        if captured.tzinfo is None:
            captured = captured.replace(tzinfo=timezone.utc)
        valid_until = getattr(row, "valid_until", None)
        if isinstance(valid_until, datetime) and valid_until.tzinfo is None:
            valid_until = valid_until.replace(tzinfo=timezone.utc)
        rc = getattr(row, "reading_count", 1)
        return cls(
            id=getattr(row, "id", None),
            event_id=int(getattr(row, "event_id")),
            captured_at=captured,
            bookmaker=str(getattr(row, "bookmaker")),
            home_moneyline=getattr(row, "home_moneyline", None),
            away_moneyline=getattr(row, "away_moneyline", None),
            home_spread=_float_or_none(getattr(row, "home_spread", None)),
            home_spread_odds=getattr(row, "home_spread_odds", None),
            away_spread_odds=getattr(row, "away_spread_odds", None),
            over_under=_float_or_none(getattr(row, "over_under", None)),
            over_odds=getattr(row, "over_odds", None),
            under_odds=getattr(row, "under_odds", None),
            home_win_probability=_float_or_none(getattr(row, "home_win_probability", None)),
            away_win_probability=_float_or_none(getattr(row, "away_win_probability", None)),
            projected_home_score=_float_or_none(getattr(row, "projected_home_score", None)),
            projected_away_score=_float_or_none(getattr(row, "projected_away_score", None)),
            reading_count=int(rc) if rc is not None else 1,
            valid_until=valid_until if isinstance(valid_until, datetime) else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "event_id": self.event_id,
            "captured_at": _iso_or_none(self.captured_at),
            "bookmaker": self.bookmaker,
            "home_moneyline": self.home_moneyline,
            "away_moneyline": self.away_moneyline,
            "home_spread": self.home_spread,
            "home_spread_odds": self.home_spread_odds,
            "away_spread_odds": self.away_spread_odds,
            "over_under": self.over_under,
            "over_odds": self.over_odds,
            "under_odds": self.under_odds,
            "home_win_probability": self.home_win_probability,
            "away_win_probability": self.away_win_probability,
            "projected_home_score": self.projected_home_score,
            "projected_away_score": self.projected_away_score,
            "reading_count": self.reading_count,
            "valid_until": _iso_or_none(self.valid_until),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> _CachedOddsSnapshot | None:
        if not isinstance(raw, dict):
            return None
        captured = _parse_iso_dt(raw.get("captured_at"))
        event_id = raw.get("event_id")
        bookmaker = raw.get("bookmaker")
        if (
            captured is None
            or not isinstance(event_id, int)
            or isinstance(event_id, bool)
            or not isinstance(bookmaker, str)
            or not bookmaker
        ):
            return None
        return cls(
            id=raw.get("id"),
            event_id=event_id,
            captured_at=captured,
            bookmaker=bookmaker,
            home_moneyline=raw.get("home_moneyline"),
            away_moneyline=raw.get("away_moneyline"),
            home_spread=raw.get("home_spread"),
            home_spread_odds=raw.get("home_spread_odds"),
            away_spread_odds=raw.get("away_spread_odds"),
            over_under=raw.get("over_under"),
            over_odds=raw.get("over_odds"),
            under_odds=raw.get("under_odds"),
            home_win_probability=raw.get("home_win_probability"),
            away_win_probability=raw.get("away_win_probability"),
            projected_home_score=raw.get("projected_home_score"),
            projected_away_score=raw.get("projected_away_score"),
            reading_count=int(raw.get("reading_count") or 1),
            valid_until=_parse_iso_dt(raw.get("valid_until")),
        )


def _event_odds_cache_signature(ev: Any) -> str:
    """Deterministic fingerprint of sportsbook-related Event columns so polls bust cache."""
    wps = getattr(ev, "win_probability_sources", None)
    betting = wps.get("betting") if isinstance(wps, dict) else None
    if isinstance(betting, dict):
        betting_sig: Any = (
            betting.get("value"),
            betting.get("away_value"),
            betting.get("draw_value"),
            betting.get("updated_at"),
            betting.get("price_read_at"),
        )
    else:
        betting_sig = betting
    payload = {
        "b": betting_sig,
        "c": wps.get("betting_book_count") if isinstance(wps, dict) else None,
        "oh": _float_or_none(getattr(ev, "opening_home_probability", None)),
        "oa": _float_or_none(getattr(ev, "opening_away_probability", None)),
        "ct": _iso_or_none(getattr(ev, "commence_time", None)),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _event_odds_cache_policy(
    ev: Any,
    *,
    clock_now: datetime,
    ev_count: int,
    owner_id: int | None,
    eid: int,
) -> tuple[int, str, str] | None:
    """Return ``(ttl_s, status, signature)`` if eligible, else ``None`` (bypass cache)."""
    if ev_count <= 1 or ev is None or owner_id != eid:
        return None
    status = str(getattr(ev, "status", None) or "").lower()
    if status in ("completed", "closed", "suspended"):
        ttl_s = UNIFIED_ODDS_CACHE_TTL_FINISHED_SECONDS
    elif status == "scheduled":
        ct = getattr(ev, "commence_time", None)
        if not isinstance(ct, datetime):
            return None
        ct_utc = ct if ct.tzinfo else ct.replace(tzinfo=timezone.utc)
        now_utc = clock_now if clock_now.tzinfo else clock_now.replace(tzinfo=timezone.utc)
        if ct_utc <= now_utc + timedelta(seconds=_UNIFIED_ODDS_SCHEDULED_CUTOFF_SECONDS):
            return None
        ttl_s = UNIFIED_ODDS_CACHE_TTL_SCHEDULED_SECONDS
    else:
        return None
    return ttl_s, status, _event_odds_cache_signature(ev)


def _ugr_l1_get(key: tuple[int, int, str, str]) -> list[_CachedOddsSnapshot] | None:
    now_mono = time.monotonic()
    with _ugr_l1_lock:
        entry = _ugr_l1_cache.get(key)
        if entry is None:
            return None
        expires_at, rows = entry
        if now_mono >= expires_at:
            _ugr_l1_cache.pop(key, None)
            return None
        _ugr_l1_cache.move_to_end(key)
        return list(rows)


def _ugr_l1_put(
    key: tuple[int, int, str, str], rows: Sequence[_CachedOddsSnapshot], ttl_s: float
) -> None:
    ttl_val = float(ttl_s)
    if ttl_val <= 0.0:
        return
    expires_at = time.monotonic() + ttl_val
    stored = list(rows)
    with _ugr_l1_lock:
        _ugr_l1_cache[key] = (expires_at, stored)
        _ugr_l1_cache.move_to_end(key)
        while len(_ugr_l1_cache) > _UNIFIED_ODDS_L1_MAX_ENTRIES:
            _ugr_l1_cache.popitem(last=False)


def _ugr_l2_redis_key(eid: int, status: str, sig: str) -> str:
    digest = hashlib.sha1(sig.encode("utf-8")).hexdigest()[:12]
    return f"{_UNIFIED_ODDS_L2_PREFIX}:{eid}:{status}:{digest}"


def _ugr_l2_redis_client():
    from app.tasks.redis_state import get_redis_client

    return get_redis_client(socket_timeout=0.5, fast_fail=True)


async def _ugr_l2_mget(
    keys: Sequence[tuple[int, int, str, str]],
) -> dict[tuple[int, int, str, str], tuple[list[_CachedOddsSnapshot], float]]:
    if not keys or not unified_odds_snapshot_cache_shared_enabled():
        return {}
    try:
        client = _ugr_l2_redis_client()
        if client is None:
            return {}
        redis_keys = [_ugr_l2_redis_key(k[1], k[2], k[3]) for k in keys]
        blobs = await asyncio.to_thread(client.mget, redis_keys)
    except Exception:
        logger.debug("unified_game_read L2 mget skipped", exc_info=True)
        return {}

    now_wall = time.time()
    hits: dict[tuple[int, int, str, str], tuple[list[_CachedOddsSnapshot], float]] = {}
    for key, blob in zip(keys, blobs or []):
        if not blob:
            continue
        try:
            raw = blob.decode("utf-8") if isinstance(blob, (bytes, bytearray)) else str(blob)
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                continue
            exp_wall = parsed.get("expires_at")
            rows_raw = parsed.get("rows")
            if (
                isinstance(exp_wall, bool)
                or not isinstance(exp_wall, (int, float))
                or not isinstance(rows_raw, list)
            ):
                continue
            remaining_s = float(exp_wall) - now_wall
            if remaining_s <= 0.0:
                continue
            snaps: list[_CachedOddsSnapshot] = []
            valid = True
            for item in rows_raw:
                snap = _CachedOddsSnapshot.from_dict(item)
                if snap is None:
                    valid = False
                    break
                snaps.append(snap)
            if valid:
                hits[key] = (snaps, remaining_s)
        except Exception:
            logger.debug("unified_game_read L2 decode skipped", exc_info=True)
    return hits


async def _ugr_l2_mset(
    items: Sequence[tuple[tuple[int, int, str, str], list[_CachedOddsSnapshot], int]],
) -> None:
    if not items or not unified_odds_snapshot_cache_shared_enabled():
        return
    try:
        client = _ugr_l2_redis_client()
        if client is None:
            return

        now_wall = time.time()

        def _write() -> None:
            pipe = client.pipeline(transaction=False)
            for key, rows, ttl_s in items:
                ttl_int = max(1, int(ttl_s))
                payload = {
                    "expires_at": now_wall + ttl_int,
                    "rows": [r.to_dict() for r in rows],
                }
                pipe.set(
                    _ugr_l2_redis_key(key[1], key[2], key[3]),
                    json.dumps(payload, separators=(",", ":")),
                    ex=ttl_int,
                )
            pipe.execute()

        await asyncio.to_thread(_write)
    except Exception:
        logger.debug("unified_game_read L2 mset skipped", exc_info=True)


def _event_external_twins_cache_policy(
    ev: Any, *, clock_now: datetime, ev_count: int
) -> tuple[str, int] | None:
    """Return ``(status, ttl_s)`` if ``ev`` is an immutable settled row safe to cache."""
    if ev_count <= 1 or ev is None:
        return None
    eid = getattr(ev, "id", None)
    if not isinstance(eid, int) or isinstance(eid, bool):
        return None
    status = str(getattr(ev, "status", None) or "").strip().lower()
    if status not in ("completed", "closed"):
        return None
    ct = getattr(ev, "commence_time", None)
    if not isinstance(ct, datetime):
        return None
    ct_utc = ct if ct.tzinfo else ct.replace(tzinfo=timezone.utc)
    now_utc = clock_now if clock_now.tzinfo else clock_now.replace(tzinfo=timezone.utc)
    if ct_utc > now_utc - _UNIFIED_EXTERNAL_TWINS_FINISHED_AGE:
        return None
    return status, UNIFIED_EXTERNAL_TWINS_TTL_SECONDS


def _ugr_ext_l1_get(key: tuple[int, int, str]) -> list[int] | None:
    now_mono = time.monotonic()
    with _ugr_ext_l1_lock:
        entry = _ugr_ext_l1_cache.get(key)
        if entry is None:
            return None
        expires_at, twin_ids = entry
        if now_mono >= expires_at:
            _ugr_ext_l1_cache.pop(key, None)
            return None
        _ugr_ext_l1_cache.move_to_end(key)
        return list(twin_ids)


def _ugr_ext_l1_put(
    key: tuple[int, int, str], twin_ids: Sequence[int], ttl_s: float
) -> None:
    ttl_val = float(ttl_s)
    if ttl_val <= 0.0:
        return
    expires_at = time.monotonic() + ttl_val
    stored = sorted({int(x) for x in twin_ids})
    with _ugr_ext_l1_lock:
        _ugr_ext_l1_cache[key] = (expires_at, stored)
        _ugr_ext_l1_cache.move_to_end(key)
        while len(_ugr_ext_l1_cache) > _UNIFIED_EXTERNAL_TWINS_L1_MAX_ENTRIES:
            _ugr_ext_l1_cache.popitem(last=False)


def _ugr_ext_l2_redis_key(eid: int, status: str) -> str:
    return f"{_UNIFIED_EXTERNAL_TWINS_L2_PREFIX}:{eid}:{status}"


async def _ugr_ext_l2_mget(
    keys: Sequence[tuple[int, int, str]],
) -> dict[tuple[int, int, str], tuple[list[int], float]]:
    if not keys or not unified_external_twins_cache_shared_enabled():
        return {}
    try:
        client = _ugr_l2_redis_client()
        if client is None:
            return {}
        redis_keys = [_ugr_ext_l2_redis_key(k[1], k[2]) for k in keys]
        blobs = await asyncio.to_thread(client.mget, redis_keys)
    except Exception:
        logger.debug("unified_game_read ext L2 mget skipped", exc_info=True)
        return {}

    now_wall = time.time()
    hits: dict[tuple[int, int, str], tuple[list[int], float]] = {}
    for key, blob in zip(keys, blobs or []):
        if not blob:
            continue
        try:
            raw = blob.decode("utf-8") if isinstance(blob, (bytes, bytearray)) else str(blob)
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                continue
            exp_wall = parsed.get("expires_at")
            ids_raw = parsed.get("ids")
            if (
                isinstance(exp_wall, bool)
                or not isinstance(exp_wall, (int, float))
                or not isinstance(ids_raw, list)
                or not all(isinstance(x, int) and not isinstance(x, bool) for x in ids_raw)
            ):
                continue
            remaining_s = float(exp_wall) - now_wall
            if remaining_s <= 0.0:
                continue
            hits[key] = (list(ids_raw), remaining_s)
        except Exception:
            logger.debug("unified_game_read ext L2 decode skipped", exc_info=True)
    return hits


async def _ugr_ext_l2_mset(
    items: Sequence[tuple[tuple[int, int, str], list[int], int]],
) -> None:
    if not items or not unified_external_twins_cache_shared_enabled():
        return
    try:
        client = _ugr_l2_redis_client()
        if client is None:
            return

        now_wall = time.time()

        def _write() -> None:
            pipe = client.pipeline(transaction=False)
            for key, twin_ids, ttl_s in items:
                ttl_int = max(1, int(ttl_s))
                payload = {
                    "expires_at": now_wall + ttl_int,
                    "ids": sorted({int(x) for x in twin_ids}),
                }
                pipe.set(
                    _ugr_ext_l2_redis_key(key[1], key[2]),
                    json.dumps(payload, separators=(",", ":")),
                    ex=ttl_int,
                )
            pipe.execute()

        await asyncio.to_thread(_write)
    except Exception:
        logger.debug("unified_game_read ext L2 mset skipped", exc_info=True)


async def _fetch_events_by_ids_for_fold(db: Any, event_ids: list[int]) -> list[Any]:
    if not event_ids:
        return []
    stmt = (
        select(Event)
        .join(Sport, Event.sport_id == Sport.id)
        .options(contains_eager(Event.sport))
        .where(
            Event.id.in_(event_ids),
            Event.status.notin_(list(RETIRED_STATUSES)),
            _pd_mod.not_a_proven_duplicate(),
        )
    )
    return list((await db.execute(stmt)).scalars().all())


def _twins_by_event_id_from_fold(fold_res: FoldResult) -> dict[int, list[int]]:
    clusters: dict[int, set[int]] = {}
    for lid_raw, sid_raw in (getattr(fold_res, "survivor_of", None) or {}).items():
        lid, sid = int(lid_raw), int(sid_raw)
        grp = clusters.setdefault(sid, {sid})
        grp.add(lid)
    twins_by_id: dict[int, list[int]] = {}
    for grp in clusters.values():
        for mid in grp:
            twins_by_id[mid] = sorted(x for x in grp if x != mid)
    return twins_by_id


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _sync_folded_betting_book_count(
    merged: dict | None,
    canonical_sources: dict | None,
    twin_bags: Sequence[dict | None],
) -> dict | None:
    """Preserve a twin's ``betting_book_count`` when the fold adopted its ``betting`` leg."""
    if not isinstance(merged, dict):
        return merged
    if "betting" not in merged:
        return merged
    if _positive_int(merged.get("betting_book_count")) is not None:
        return merged
    from app.utils.aggregation import parse_source_entry

    if (
        isinstance(canonical_sources, dict)
        and parse_source_entry(canonical_sources.get("betting"))[0] is not None
    ):
        return merged
    for bag in twin_bags:
        if not isinstance(bag, dict):
            continue
        if parse_source_entry(bag.get("betting"))[0] is None:
            continue
        cnt = _positive_int(bag.get("betting_book_count"))
        if cnt is not None:
            out = dict(merged)
            out["betting_book_count"] = cnt
            return out
    return merged


def _default_odds_query_fn():
    from app.routes.events import latest_odds_per_bookmaker_query

    return latest_odds_per_bookmaker_query


def _empty_fold_result(events: Sequence[Any]) -> FoldResult:
    return FoldResult(
        events=list(events),
        merged_sources={},
        dropped_ids=[],
        survivor_of={},
        merged_opening={},
        flipped_loser_ids=set(),
    )


def _extract_sport_pairs(rows: Sequence[Any]) -> list[tuple[int, str]]:
    pairs: list[tuple[int, str]] = []
    for r in rows:
        if hasattr(r, "home_team_name"):
            continue
        if hasattr(r, "id") and hasattr(r, "key"):
            sid, sk = r.id, r.key
        elif isinstance(r, (tuple, list)) and len(r) == 2:
            sid, sk = r[0], r[1]
        else:
            continue
        if (
            isinstance(sid, int)
            and not isinstance(sid, bool)
            and isinstance(sk, str)
            and sk
        ):
            pairs.append((sid, sk))
    return pairs


async def _fetch_external_candidates_batch(
    db: Any,
    events: list[Any],
    *,
    sport_key_fallback: str | None,
    include_same_league_external: bool,
    exclude_page_ids: set[int] | None = None,
) -> tuple[list[Any], bool]:
    """Read untagged catch-all, cross-board, and external same-league twins in O(1) SQL."""
    event_ids = {int(e.id) for e in events if getattr(e, "id", None) is not None}
    if not event_ids:
        return [], True
    page_ids = event_ids | (exclude_page_ids or set())

    by_group: dict[tuple[str, bool], list[Any]] = {}
    all_target_keys: set[str] = set()
    other_prefixes: set[str] = set()
    same_day_leagues: set[str] = set()

    for ev in events:
        sk = loaded_sport_key(ev) or sport_key_fallback
        ct = getattr(ev, "commence_time", None)
        if not sk or not isinstance(ct, datetime):
            continue
        if not getattr(ev, "home_team_name", None) or not getattr(ev, "away_team_name", None):
            continue
        extra_keys = _serve_fold_mod._extra_foldable_sport_keys(sk)
        if include_same_league_external:
            extra_keys = [sk, *[k for k in extra_keys if k != sk]]
        is_catchall = sk.endswith("_other")
        if is_catchall:
            other_prefixes.add(_serve_fold_mod._sport_prefix(sk))
        for k in extra_keys:
            all_target_keys.add(k)
        anchored_claim = (
            sk in _REVERSED_SAME_DAY_ANCHORED_CLAIM_LEAGUES
            and _group_is_id_anchored([ev])
        )
        if anchored_claim:
            same_day_leagues.add(sk)
        by_group.setdefault((sk, anchored_claim), []).append(ev)

    if not by_group:
        return [], True

    # Single compact lookup on `sports` so leagues without catch-all/sibling rows
    # pay zero Event queries (and SQLite team-page tests with 1 sport stay fast).
    sport_clauses: list[Any] = []
    if all_target_keys:
        sport_clauses.extend(Sport.key == k for k in sorted(all_target_keys))
    for prefix in sorted(other_prefixes):
        sport_clauses.append(Sport.key.like(f"{prefix}%"))
    if not sport_clauses:
        return [], True

    if other_prefixes:
        sp_stmt = select(Sport.id, Sport.key).where(or_(*sport_clauses))
        sp_rows = (await db.execute(sp_stmt)).all()
    else:
        sp_stmt = select(Sport).where(or_(*sport_clauses))
        sp_rows = (await db.execute(sp_stmt)).scalars().all()
        if not sp_rows:
            return [], True

    key_to_sport_id: dict[str, int] = {}
    prefix_to_sport_ids: dict[str, list[int]] = {}
    for sid, sk in _extract_sport_pairs(sp_rows):
        key_to_sport_id[sk] = sid
        prefix_to_sport_ids.setdefault(_serve_fold_mod._sport_prefix(sk), []).append(sid)

    group_clauses: list[Any] = []
    for (sk, anchored_claim), group_evs in by_group.items():
        if sk.endswith("_other"):
            sids = sorted(
                set(prefix_to_sport_ids.get(_serve_fold_mod._sport_prefix(sk), []))
            )
        else:
            tkeys = _serve_fold_mod._extra_foldable_sport_keys(sk)
            if include_same_league_external:
                tkeys = [sk, *[k for k in tkeys if k != sk]]
            sids = sorted({key_to_sport_id[k] for k in tkeys if k in key_to_sport_id})
        if not sids:
            continue
        commence_times = [
            ct for e in group_evs if isinstance((ct := getattr(e, "commence_time", None)), datetime)
        ]
        if not commence_times:
            continue
        aware = any(ct.tzinfo is not None for ct in commence_times)
        norm_times = [
            (ct if ct.tzinfo is not None else ct.replace(tzinfo=timezone.utc))
            if aware
            else ct
            for ct in commence_times
        ]
        pad_hi = _serve_fold_mod.PAD_BAND[1]
        midnights = [_serve_fold_mod._utc_day_bounds(ct)[0] for ct in norm_times]
        min_lo = min(min(norm_times) - pad_hi, min(midnights))
        max_hi = max(max(norm_times) + pad_hi, max(midnights))
        bbox_pred = Event.commence_time.between(min_lo, max_hi)
        time_pred = _serve_fold_mod._coalesced_list_time_predicate(commence_times)
        for sid in sids:
            group_clauses.append(and_(Event.sport_id == sid, bbox_pred, time_pred))
        if anchored_claim and sk in key_to_sport_id:
            unique_cts = list({ct for ct in commence_times})
            day_bounds = [_serve_fold_mod._utc_day_bounds(ct) for ct in set(norm_times)]
            claim_preds = [
                _serve_fold_mod._same_day_idless_claim_predicate(ct)
                for ct in unique_cts
            ]
            group_clauses.append(
                and_(
                    Event.sport_id == key_to_sport_id[sk],
                    Event.commence_time >= min(b[0] for b in day_bounds),
                    Event.commence_time < max(b[1] for b in day_bounds),
                    or_(*claim_preds),
                )
            )

    if not group_clauses:
        return [], True

    batch_cap = _serve_fold_mod.CANDIDATE_CAP * 4
    shared_preds = (
        Event.status.notin_(list(RETIRED_STATUSES)),
        _pd_mod.not_a_proven_duplicate(),
        _serve_fold_mod._has_priced_signal_predicate(),
    )
    page_exclusion = Event.id.notin_(sorted(page_ids))
    if _is_postgres_session(db) and len(group_clauses) > 1:
        # Execute each (sport_id, time-band) group as its own UNION arm so PG
        # uses narrow index/bitmap scans per arm instead of collapsing OR() into
        # a multi-week scan (#13573), while keeping large page_ids NOT IN once
        # on the outer join rather than repeated per UNION arm (#14074).
        sub_queries = [
            select(Event.id.label("id")).where(*shared_preds, clause)
            for clause in group_clauses
        ]
        cand_cte = union(*sub_queries).cte("ugr_ext_cand")
        stmt = (
            select(Event)
            .join(cand_cte, Event.id == cand_cte.c.id)
            .join(Sport, Event.sport_id == Sport.id)
            .options(contains_eager(Event.sport))
            .where(page_exclusion)
            .limit(batch_cap)
        )
    else:
        stmt = (
            select(Event)
            .join(Sport, Event.sport_id == Sport.id)
            .options(contains_eager(Event.sport))
            .where(page_exclusion, *shared_preds, or_(*group_clauses))
            .limit(batch_cap)
        )
    rows = list((await db.execute(stmt)).scalars().all())
    extras = [
        r for r in rows if getattr(r, "id", None) is not None and int(r.id) not in page_ids
    ]
    return extras, len(rows) < batch_cap


def _absorb_external_without_dropping_page(
    events: list[Any],
    page_ids: set[int],
    inner: FoldResult,
    extra_by_id: dict[int, Any],
    *,
    fold_fn=fold_twin_events,
) -> tuple[FoldResult, dict[int, list[Any]]]:
    """Attach external twin absorptions to each surviving/kept page event cleanly."""
    absorbed_by_survivor: dict[int, list[Any]] = {}
    extra_ids = set(extra_by_id)

    # First resolve which page events survive vs collapse using _keep_page_survivor,
    # ensuring no external *_other row ever replaces a page event.
    kept = _serve_fold_mod._keep_page_survivor(events, page_ids, inner, fold_fn=fold_fn)
    kept_by_id = {int(e.id): e for e in kept.events if getattr(e, "id", None) is not None}

    # Build direct clusters from `inner` so external candidates absorbed directly
    # into a cluster (whether the page row or the external row won `_elect`)
    # attach to the kept page survivor with corner-flip tracking preserved.
    cluster_members: dict[int, list[int]] = {}
    for lid, sid in inner.survivor_of.items():
        cluster_members.setdefault(int(sid), [int(sid)]).append(int(lid))
    for sid, mems in cluster_members.items():
        page_winner_id: int | None = None
        if sid in kept_by_id:
            page_winner_id = sid
        else:
            for m in mems:
                if m in kept_by_id:
                    page_winner_id = m
                    break
        if page_winner_id is None:
            continue
        winner_flipped_vs_cluster = page_winner_id in inner.flipped_loser_ids
        rows_for_winner: list[Any] = []
        for mid in sorted(set(mems)):
            if mid == page_winner_id or mid not in extra_ids:
                continue
            ext_row = extra_by_id[mid]
            member_flipped = (mid in inner.flipped_loser_ids) != winner_flipped_vs_cluster
            if member_flipped:
                setattr(ext_row, "_serve_fold_corner_flipped", True)
            rows_for_winner.append(ext_row)
        if rows_for_winner:
            absorbed_by_survivor[page_winner_id] = rows_for_winner

    return kept, absorbed_by_survivor


async def _fetch_odds_snapshots(
    db: Any,
    odds_query_ids: list[int],
    odds_query_fn: Any,
    *,
    single_event: bool = False,
) -> list[Any]:
    if not odds_query_ids:
        return []
    if _is_sqlite_session(db):
        stmt = (
            select(OddsSnapshot)
            .where(OddsSnapshot.event_id.in_(odds_query_ids))
            .order_by(OddsSnapshot.captured_at.desc(), OddsSnapshot.id.desc())
        )
        rows = list((await db.execute(stmt)).scalars().all())
    else:
        rows = list((await db.execute(odds_query_fn(odds_query_ids))).scalars().all())
    return [
        s
        for s in rows
        if not isinstance(s, (Event, Sport))
        and isinstance(getattr(s, "bookmaker", None), str)
        and isinstance(getattr(s, "captured_at", None), datetime)
        and (single_event or isinstance(getattr(s, "event_id", None), int))
    ]


async def _fetch_odds_snapshots_parallel(
    db: Any,
    uncached_ids: list[int],
    odds_query_fn: Any,
    *,
    async_engine: AsyncEngine,
) -> list[Any]:
    """Fetch cold multi-event odds snapshots across up to 3 balanced chunks
    concurrently when pool headroom allows (#13573).

    Chunk 0 reuses ``db`` (inside the caller's savepoint); extra chunks use
    short-lived sessions and convert rows to ``_CachedOddsSnapshot`` before exit.
    """
    k = min(3, max(2, len(uncached_ids) // 8))
    chunks: list[list[int]] = [[] for _ in range(k)]
    for idx, eid in enumerate(uncached_ids):
        chunks[idx % k].append(eid)
    chunks = [c for c in chunks if c]
    if len(chunks) <= 1 or not parallel_pool_headroom_ok(
        async_engine, needed=len(chunks) - 1, reserve=3
    ):
        return await _fetch_odds_snapshots(db, uncached_ids, odds_query_fn, single_event=False)

    async def _fetch_extra_chunk(chunk_ids: list[int]) -> list[_CachedOddsSnapshot]:
        async with AsyncSession(bind=async_engine, expire_on_commit=False) as extra_db:
            rows = await _fetch_odds_snapshots(
                extra_db, chunk_ids, odds_query_fn, single_event=False
            )
            return [_CachedOddsSnapshot.from_orm(s) for s in rows]

    results = await asyncio.gather(
        _fetch_odds_snapshots(db, chunks[0], odds_query_fn, single_event=False),
        *(_fetch_extra_chunk(c) for c in chunks[1:]),
        return_exceptions=True,
    )
    combined: list[Any] = []
    first_exc: BaseException | None = None
    for res in results:
        if isinstance(res, BaseException):
            if first_exc is None:
                first_exc = res
        else:
            combined.extend(res)
    if first_exc is not None:
        raise first_exc
    return combined


async def _prefetch_page_odds(
    *,
    async_engine: AsyncEngine,
    ev_list: list[Any],
    initial_page_ids: list[int],
    clock_now: datetime,
    bind_token: int,
    use_odds_cache: bool,
    default_query_fn: Any,
) -> tuple[
    dict[int, list[_CachedOddsSnapshot]] | None,
    dict[tuple[int, int, str, str], tuple[list[_CachedOddsSnapshot], float]],
    set[tuple[int, int, str, str]],
]:
    """Prefetch L2 cached odds and cold DB odds for page events concurrently with Step 1."""
    try:
        ev_by_id = {
            int(e.id): e for e in ev_list if getattr(e, "id", None) is not None
        }
        ev_count = len(ev_list)
        l2_candidates: list[tuple[int, tuple[int, int, str, str]]] = []
        db_miss_ids: list[int] = []
        for qid in initial_page_ids:
            if use_odds_cache:
                policy = _event_odds_cache_policy(
                    ev_by_id.get(qid),
                    clock_now=clock_now,
                    ev_count=ev_count,
                    owner_id=qid,
                    eid=qid,
                )
                if policy is None:
                    db_miss_ids.append(qid)
                    continue
                _ttl_s, ev_status, sig = policy
                l1_key = (bind_token, qid, ev_status, sig)
                if _ugr_l1_get(l1_key) is not None:
                    continue
                l2_candidates.append((qid, l1_key))
            else:
                db_miss_ids.append(qid)

        l2_keys = [k for _, k in l2_candidates]
        l2_checked_keys = set(l2_keys)
        l2_hits: dict[
            tuple[int, int, str, str], tuple[list[_CachedOddsSnapshot], float]
        ] = {}
        if l2_candidates:
            l2_hits = await _ugr_l2_mget(l2_keys)
            for qid, l1_key in l2_candidates:
                if l1_key not in l2_hits:
                    db_miss_ids.append(qid)

        if not db_miss_ids:
            return {}, l2_hits, l2_checked_keys

        if not parallel_pool_headroom_ok(async_engine, needed=1, reserve=3):
            return {}, l2_hits, l2_checked_keys

        if (
            unified_odds_parallel_chunks_enabled()
            and len(db_miss_ids) >= 16
            and parallel_pool_headroom_ok(async_engine, needed=2, reserve=3)
        ):
            mid = (len(db_miss_ids) + 1) // 2
            chunks = [db_miss_ids[:mid], db_miss_ids[mid:]]
        else:
            chunks = [db_miss_ids]

        async def _fetch_chunk(chunk_ids: list[int]) -> list[_CachedOddsSnapshot]:
            async with AsyncSession(bind=async_engine, expire_on_commit=False) as extra_db:
                rows = await _fetch_odds_snapshots(
                    extra_db, chunk_ids, default_query_fn, single_event=False
                )
                return [_CachedOddsSnapshot.from_orm(s) for s in rows]

        chunk_results = await asyncio.gather(*(_fetch_chunk(c) for c in chunks))
        db_fetched_by_eid: dict[int, list[_CachedOddsSnapshot]] = {
            qid: [] for qid in db_miss_ids
        }
        for chunk_rows in chunk_results:
            for row in chunk_rows:
                if row.event_id in db_fetched_by_eid:
                    db_fetched_by_eid[row.event_id].append(row)
        return db_fetched_by_eid, l2_hits, l2_checked_keys
    except Exception:
        logger.debug(
            "unified game read: background page odds prefetch skipped",
            exc_info=True,
        )
        return None, {}, set()


async def load_unified_game_reads(
    db: Any,
    events: Sequence[Any],
    *,
    sport_key: str | None = None,
    collapse_in_page: bool = True,
    include_same_league_external: bool = True,
    include_odds: bool = True,
    odds_event_id_filter: set[int] | None = None,
    include_live_projections: bool = False,
    include_recent_projections: bool = False,
    include_fold_revision: bool = False,
    include_series_fold_ids: bool = False,
    post_fold_filter_fn: Callable[[list[Any]], Awaitable[list[Any]]] | None = None,
    fold_fn=fold_twin_events,
    fold_card_fn=None,
    fold_sources_fn=None,
    fold_revision_fn=None,
    odds_query_fn=None,
    on_stage: Callable[[str], None] | None = None,
    on_folded_map_ready: Callable[
        [list[Any], dict[int, Any], dict[int, tuple[int, ...]]], None
    ]
    | None = None,
    stage_timer_fn: Callable[[str], Any] | None = None,
    fault_tolerant_external: bool = False,
    fault_tolerant_odds: bool = False,
    now: datetime | None = None,
) -> UnifiedGameReadBatch:
    """Load canonical folded sources and sportsbook consensus for a page of events."""
    ev_list = list(events)
    if not ev_list:
        return UnifiedGameReadBatch(
            events=[],
            by_id={},
            fold_result=_empty_fold_result([]),
            folded_card_map={},
            odds_map={},
            complete=True,
        )

    def _stage_ctx(stage_name: str):
        return stage_timer_fn(stage_name) if stage_timer_fn is not None else nullcontext()

    clock_now = now or datetime.now(timezone.utc)
    complete = True
    odds_complete = True
    odds_resolved = False
    runtime_absorbed_rows: dict[int, list[Any]] = {}
    fold_result = _empty_fold_result(ev_list)
    default_query_fn = _default_odds_query_fn()
    query_fn = odds_query_fn or default_query_fn
    use_odds_cache = (
        _is_postgres_session(db)
        and query_fn is default_query_fn
        and unified_odds_snapshot_cache_enabled()
    )
    page_odds_task: asyncio.Task[
        tuple[
            dict[int, list[_CachedOddsSnapshot]] | None,
            dict[tuple[int, int, str, str], tuple[list[_CachedOddsSnapshot], float]],
            set[tuple[int, int, str, str]],
        ]
    ] | None = None
    if (
        include_odds
        and len(ev_list) > 1
        and query_fn is default_query_fn
        and _is_postgres_session(db)
        and "execute" not in vars(db)
        and "begin_nested" not in vars(db)
    ):
        prefetch_engine = resolve_postgres_async_engine(db)
        if prefetch_engine is not None:
            initial_page_ids: list[int] = []
            seen_init_ids: set[int] = set()
            for ev in ev_list:
                eid = getattr(ev, "id", None)
                if eid is None:
                    continue
                ieid = int(eid)
                if odds_event_id_filter is not None and ieid not in odds_event_id_filter:
                    continue
                if ieid not in seen_init_ids:
                    seen_init_ids.add(ieid)
                    initial_page_ids.append(ieid)
            if initial_page_ids:
                page_odds_task = asyncio.create_task(
                    _prefetch_page_odds(
                        async_engine=prefetch_engine,
                        ev_list=ev_list,
                        initial_page_ids=initial_page_ids,
                        clock_now=clock_now,
                        bind_token=_session_bind_token(db),
                        use_odds_cache=use_odds_cache,
                        default_query_fn=default_query_fn,
                    ),
                    name="ugr-prefetch-page-odds",
                )

    try:
        # 1. External + runtime twin fold
        if len(ev_list) == 1 and not collapse_in_page and include_same_league_external:
            ev0 = ev_list[0]
            try:
                async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_external):
                    abs_rows, complete = await _serve_fold_mod.serve_fold_absorbed_rows_with_completeness(
                        db, ev0, keep_page_survivor=True
                    )
                if abs_rows:
                    runtime_absorbed_rows[int(ev0.id)] = abs_rows
            except Exception:
                if not fault_tolerant_external:
                    raise
                logger.exception(
                    "unified game read: external fold failed for event %s",
                    getattr(ev0, "id", None),
                )
                complete = False
        else:
            extras: list[Any] = []
            page_ids = {
                int(e.id) for e in ev_list if getattr(e, "id", None) is not None
            }
            use_ext_cache = (
                collapse_in_page
                and include_same_league_external
                and fold_fn is fold_twin_events
                and _is_postgres_session(db)
                and unified_external_twins_cache_enabled()
            )
            uncached_for_ext = ev_list
            cached_external_ids: list[int] = []
            ext_miss_cache_keys: dict[int, tuple[tuple[int, int, str], int]] = {}
            if use_ext_cache:
                ext_bind_token = _session_bind_token(db)
                uncached_for_ext = []
                cached_ext_id_set: set[int] = set()
                ext_l2_candidates: list[tuple[Any, int, tuple[int, int, str], int]] = []
                for ev in ev_list:
                    policy = _event_external_twins_cache_policy(
                        ev, clock_now=clock_now, ev_count=len(ev_list)
                    )
                    if policy is None:
                        uncached_for_ext.append(ev)
                        continue
                    eid = int(ev.id)
                    ev_status, ttl_s = policy
                    ext_key = (ext_bind_token, eid, ev_status)
                    l1_tids = _ugr_ext_l1_get(ext_key)
                    if l1_tids is not None:
                        for tid in l1_tids:
                            if tid not in page_ids:
                                cached_ext_id_set.add(tid)
                    else:
                        ext_l2_candidates.append((ev, eid, ext_key, ttl_s))
                if ext_l2_candidates:
                    ext_l2_hits = await _ugr_ext_l2_mget(
                        [k for _, _, k, _ in ext_l2_candidates]
                    )
                    for ev, eid, ext_key, ttl_s in ext_l2_candidates:
                        if ext_key in ext_l2_hits:
                            l2_tids, l2_rem_s = ext_l2_hits[ext_key]
                            eff_ttl_s = min(float(ttl_s), l2_rem_s)
                            if eff_ttl_s > 0.0:
                                _ugr_ext_l1_put(ext_key, l2_tids, eff_ttl_s)
                            for tid in l2_tids:
                                if tid not in page_ids:
                                    cached_ext_id_set.add(tid)
                        else:
                            ext_miss_cache_keys[eid] = (ext_key, ttl_s)
                            uncached_for_ext.append(ev)
                cached_external_ids = sorted(cached_ext_id_set)

            try:
                async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_external):
                    if uncached_for_ext:
                        extras, complete = await _fetch_external_candidates_batch(
                            db,
                            uncached_for_ext,
                            sport_key_fallback=sport_key,
                            include_same_league_external=include_same_league_external,
                            exclude_page_ids=page_ids,
                        )
                    else:
                        extras, complete = [], True
                    if cached_external_ids:
                        existing_extra_ids = {
                            int(r.id) for r in extras if getattr(r, "id", None) is not None
                        }
                        need_ext_ids = [
                            tid
                            for tid in cached_external_ids
                            if tid not in existing_extra_ids
                        ]
                        if need_ext_ids:
                            extras.extend(
                                await _fetch_events_by_ids_for_fold(db, need_ext_ids)
                            )
            except Exception:
                if not fault_tolerant_external:
                    raise
                logger.exception("unified game read: batch external candidate lookup failed")
                complete = False

            fold_for_ext_cache: FoldResult | None = None
            ext_fold_ok = False
            try:
                if extras:
                    extra_by_id = {int(r.id): r for r in extras}
                    if collapse_in_page:
                        inner = fold_fn(ev_list + extras)
                        fold_for_ext_cache = inner
                        fold_result, runtime_absorbed_rows = _absorb_external_without_dropping_page(
                            ev_list, page_ids, inner, extra_by_id, fold_fn=fold_fn
                        )
                        ev_list = list(fold_result.events)
                    else:
                        # Preserve every requested event slot (e.g. mixed team/container/
                        # league rails that already chose their cards) while folding extras.
                        for ev in ev_list:
                            eid = getattr(ev, "id", None)
                            if eid is None:
                                continue
                            inner = fold_fn([ev, *extras])
                            _kept, ext_map = _absorb_external_without_dropping_page(
                                [ev], {int(eid)}, inner, extra_by_id, fold_fn=fold_fn
                            )
                            if int(eid) in ext_map:
                                runtime_absorbed_rows[int(eid)] = ext_map[int(eid)]
                elif collapse_in_page:
                    fold_result = fold_fn(ev_list)
                    fold_for_ext_cache = fold_result
                    ev_list = list(fold_result.events)
                ext_fold_ok = True
            except Exception:
                if not fault_tolerant_external:
                    raise
                logger.exception("unified game read: twin fold failed; keeping unfolded page")

            if (
                complete
                and use_ext_cache
                and ext_miss_cache_keys
                and ext_fold_ok
                and fold_for_ext_cache is not None
            ):
                twins_map = _twins_by_event_id_from_fold(fold_for_ext_cache)
                ext_to_l2: list[tuple[tuple[int, int, str], list[int], int]] = []
                for eid, (ext_key, ttl_s) in ext_miss_cache_keys.items():
                    tids = twins_map.get(eid, [])
                    _ugr_ext_l1_put(ext_key, tids, ttl_s)
                    ext_to_l2.append((ext_key, tids, ttl_s))
                if ext_to_l2:
                    await _ugr_ext_l2_mset(ext_to_l2)

        if on_stage is not None:
            on_stage("event_twin_fold")

        if post_fold_filter_fn is not None and ev_list:
            ev_list = list(await post_fold_filter_fn(ev_list))

        # Build in-page non-flipped loser map alongside external absorbed rows
        all_page_by_id = {int(e.id): e for e in events if getattr(e, "id", None) is not None}
        flipped_losers = set(getattr(fold_result, "flipped_loser_ids", None) or ())
        inpage_absorbed_by_surv: dict[int, list[Any]] = {}
        for loser_id, surv_id in (getattr(fold_result, "survivor_of", None) or {}).items():
            if int(loser_id) in all_page_by_id and int(surv_id) != int(loser_id):
                row = all_page_by_id[int(loser_id)]
                if int(loser_id) in flipped_losers:
                    setattr(row, "_serve_fold_corner_flipped", True)
                inpage_absorbed_by_surv.setdefault(int(surv_id), []).append(row)

        # 2. Tagged duplicate fold (batched or with revision)
        folded_card_map: dict[int, _pd_mod.FoldedCardNumbers] = {}
        revisions_by_id: dict[int, dict[str, int] | None] = {}
        combined_absorbed_by_id: dict[int, list[Any]] = {}
        for ev in ev_list:
            eid = int(ev.id)
            seen_a: dict[int, Any] = {}
            for row in [
                *inpage_absorbed_by_surv.get(eid, ()),
                *runtime_absorbed_rows.get(eid, ()),
            ]:
                seen_a.setdefault(int(row.id), row)
            combined_absorbed_by_id[eid] = [seen_a[k] for k in sorted(seen_a)]

        if include_fold_revision:
            rev_loader = fold_revision_fn or _pd_mod.folded_probability_sources_with_revision
            for ev in ev_list:
                eid = int(ev.id)
                abs_for_ev = combined_absorbed_by_id.get(eid, ())
                non_flipped_abs = [
                    r for r in abs_for_ev if not _pd_mod.is_corner_flipped_absorbed(r)
                ]
                flipped_abs_ids = {
                    int(r.id) for r in abs_for_ev if _pd_mod.is_corner_flipped_absorbed(r)
                }
                try:
                    async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_external):
                        sources, rev = await rev_loader(db, ev, abs_for_ev)
                except Exception:
                    if not fault_tolerant_external:
                        raise
                    logger.exception(
                        "unified game read: revision fold failed for event %s; "
                        "keeping own/runtime sources",
                        eid,
                    )
                    complete = False
                    oriented_pairs_fb: list[tuple[int, dict | None]] = []
                    for abs_row in abs_for_ev:
                        raw_bag = getattr(abs_row, "win_probability_sources", None)
                        if _pd_mod.is_corner_flipped_absorbed(abs_row) and raw_bag:
                            ok, turned = _pd_mod.flip_probability_sources(raw_bag)
                            oriented_bag = turned if ok else None
                        else:
                            oriented_bag = raw_bag
                        oriented_pairs_fb.append((int(abs_row.id), oriented_bag))
                    sources = (
                        _pd_mod.merge_probability_sources(
                            getattr(ev, "win_probability_sources", None),
                            oriented_pairs_fb,
                            event_status=getattr(ev, "status", None),
                            now=clock_now,
                        )
                        if oriented_pairs_fb
                        else getattr(ev, "win_probability_sources", None)
                    )
                    rev = None

                if include_series_fold_ids:
                    try:
                        async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_external):
                            series_ids = await _pd_mod.folded_series_event_ids(db, eid, non_flipped_abs)
                    except Exception:
                        if not fault_tolerant_external:
                            raise
                        logger.exception(
                            "unified game read: series fold ids failed for event %s",
                            eid,
                        )
                        complete = False
                        series_ids = [eid, *(int(r.id) for r in non_flipped_abs)]
                    fold_abs_ids = tuple(
                        int(tid)
                        for tid in series_ids
                        if int(tid) != eid and int(tid) not in flipped_abs_ids
                    )
                else:
                    seen_ids: set[int] = set()
                    fold_abs_list: list[int] = []
                    # #16534: the vector also names a reversed tennis row, whose
                    # stored prices stand the other way round. Its reading is
                    # already in ``sources``, turned; its id goes no further. If it
                    # cannot be told which rows those are, no labelled row's is used.
                    rev_rows = rev if isinstance(rev, dict) else {}
                    turned_ids: frozenset[int] = frozenset()
                    if len(rev_rows) > 1:
                        try:
                            async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_external):
                                turned_ids = await _pd_mod.turned_series_event_ids(db, ev)
                        except Exception:
                            if not fault_tolerant_external:
                                raise
                            logger.exception(
                                "unified game read: reversed rows unknown for event %s", eid
                            )
                            complete = False
                            rev_rows = {}
                    for raw_k in rev_rows:
                        try:
                            kid = int(raw_k)
                        except (TypeError, ValueError):
                            continue
                        if (
                            kid != eid
                            and kid not in flipped_abs_ids
                            and kid not in turned_ids
                            and kid not in seen_ids
                        ):
                            seen_ids.add(kid)
                            fold_abs_list.append(kid)
                    for r in non_flipped_abs:
                        rid = int(r.id)
                        if rid != eid and rid not in seen_ids:
                            seen_ids.add(rid)
                            fold_abs_list.append(rid)
                    fold_abs_ids = tuple(fold_abs_list)

                sources = _sync_folded_betting_book_count(
                    sources,
                    getattr(ev, "win_probability_sources", None),
                    [getattr(r, "win_probability_sources", None) for r in abs_for_ev],
                )
                open_h = getattr(ev, "opening_home_probability", None)
                open_a = getattr(ev, "opening_away_probability", None)
                open_pairs = [
                    (
                        int(r.id),
                        getattr(r, "opening_home_probability", None),
                        getattr(r, "opening_away_probability", None),
                    )
                    for r in non_flipped_abs
                ]
                merged_opening = (
                    _pd_mod.merge_opening_line(open_h, open_a, open_pairs)
                    if open_pairs
                    else (open_h, open_a)
                )
                folded_card_map[eid] = _pd_mod.FoldedCardNumbers(
                    win_probability_sources=sources,
                    opening=merged_opening,
                    absorbed_ids=fold_abs_ids,
                )
                revisions_by_id[eid] = rev
        else:
            if fold_sources_fn is not None:
                try:
                    async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_external):
                        raw_sources_map = await fold_sources_fn(db, ev_list)
                    folded_card_map = {
                        eid: _pd_mod.FoldedCardNumbers(
                            win_probability_sources=srcs,
                            opening=(None, None),
                            absorbed_ids=(),
                        )
                        for eid, srcs in (raw_sources_map or {}).items()
                    }
                except Exception:
                    if not fault_tolerant_external:
                        raise
                    logger.exception(
                        "unified game read: tagged source fold failed; "
                        "keeping own/runtime sources"
                    )
                    complete = False
                    folded_card_map = {}
            else:
                card_loader = fold_card_fn or _pd_mod.folded_card_numbers_batch
                try:
                    async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_external):
                        folded_card_map = await card_loader(db, ev_list)
                except Exception:
                    if not fault_tolerant_external:
                        raise
                    logger.exception(
                        "unified game read: tagged card fold failed; "
                        "keeping own/runtime sources"
                    )
                    complete = False
                    folded_card_map = {}

            # Merge tagged sources/opening + oriented runtime absorbed rows identically to get_event
            updated_card_map: dict[int, _pd_mod.FoldedCardNumbers] = {}
            for ev in ev_list:
                eid = int(ev.id)
                own_sources = getattr(ev, "win_probability_sources", None)
                card = folded_card_map.get(eid)
                base_sources = (
                    card.win_probability_sources
                    if card is not None and card.win_probability_sources is not None
                    else own_sources
                )
                base_opening = (
                    card.opening
                    if card is not None
                    else (
                        getattr(ev, "opening_home_probability", None),
                        getattr(ev, "opening_away_probability", None),
                    )
                )
                if base_opening == (None, None) and (
                    getattr(ev, "opening_home_probability", None) is not None
                    or getattr(ev, "opening_away_probability", None) is not None
                ):
                    base_opening = (
                        getattr(ev, "opening_home_probability", None),
                        getattr(ev, "opening_away_probability", None),
                    )
                base_absorbed_ids = list((card.absorbed_ids if card is not None else ()) or ())

                absorbed_for_ev = combined_absorbed_by_id.get(eid, ())
                oriented_pairs: list[tuple[int, dict | None]] = []
                opening_pairs: list[tuple[int, object, object]] = []
                twin_bags: list[dict | None] = []
                seen_abs_ids = set(base_absorbed_ids)

                for abs_row in absorbed_for_ev:
                    aid = int(abs_row.id)
                    raw_bag = getattr(abs_row, "win_probability_sources", None)
                    flipped = _pd_mod.is_corner_flipped_absorbed(abs_row)
                    if flipped and raw_bag:
                        ok, turned = _pd_mod.flip_probability_sources(raw_bag)
                        oriented_bag = turned if ok else None
                    else:
                        oriented_bag = raw_bag
                    oriented_pairs.append((aid, oriented_bag))
                    twin_bags.append(oriented_bag)
                    if not flipped:
                        opening_pairs.append(
                            (
                                aid,
                                getattr(abs_row, "opening_home_probability", None),
                                getattr(abs_row, "opening_away_probability", None),
                            )
                        )
                        if aid not in seen_abs_ids:
                            base_absorbed_ids.append(aid)
                            seen_abs_ids.add(aid)

                merged_sources = (
                    _pd_mod.merge_probability_sources(
                        base_sources,
                        oriented_pairs,
                        event_status=getattr(ev, "status", None),
                        now=clock_now,
                    )
                    if oriented_pairs
                    else (dict(base_sources) if isinstance(base_sources, dict) else base_sources)
                )
                merged_sources = _sync_folded_betting_book_count(
                    merged_sources, own_sources, twin_bags
                )
                merged_opening = (
                    _pd_mod.merge_opening_line(base_opening[0], base_opening[1], opening_pairs)
                    if opening_pairs
                    else base_opening
                )
                updated_card_map[eid] = _pd_mod.FoldedCardNumbers(
                    win_probability_sources=merged_sources,
                    opening=merged_opening,
                    absorbed_ids=tuple(base_absorbed_ids),
                )
            folded_card_map = updated_card_map

        # 3. Same-orientation absorbed IDs + unified sportsbook snapshot read
        owner_by_event_id: dict[int, int] = {}
        odds_query_ids: list[int] = []
        same_orient_ids_by_ev: dict[int, tuple[int, ...]] = {}

        for ev in ev_list:
            eid = int(ev.id)
            card = folded_card_map.get(eid)
            abs_ids: list[int] = []
            seen_tids: set[int] = set()
            for tid in (card.absorbed_ids if card is not None else ()) or ():
                itid = int(tid)
                if itid != eid and itid not in seen_tids:
                    seen_tids.add(itid)
                    abs_ids.append(itid)
            if not include_series_fold_ids:
                for row in combined_absorbed_by_id.get(eid, ()):
                    if not _pd_mod.is_corner_flipped_absorbed(row):
                        itid = int(row.id)
                        if itid != eid and itid not in seen_tids:
                            seen_tids.add(itid)
                            abs_ids.append(itid)
            same_orient_ids_by_ev[eid] = tuple(abs_ids)

            if not include_odds:
                continue
            if odds_event_id_filter is not None and eid not in odds_event_id_filter:
                continue
            if eid not in owner_by_event_id:
                owner_by_event_id[eid] = eid
                odds_query_ids.append(eid)
            for tid in abs_ids:
                if tid not in owner_by_event_id:
                    owner_by_event_id[tid] = eid
                    odds_query_ids.append(tid)

        raw_snapshots_by_owner: dict[int, list[Any]] = {}
        latest_snaps_by_owner: dict[int, list[Any]] = {}
        odds_map: dict[int, dict[str, Any]] = {}

        if on_folded_map_ready is not None:
            on_folded_map_ready(ev_list, folded_card_map, same_orient_ids_by_ev)

        _apply_live_line_projection = None
        _event_state_clock = None
        if include_live_projections:
            from app.utils.live_line_clock import (
                apply_live_line_projection as _apply_live_line_projection,
                event_state_clock as _event_state_clock,
            )

        if include_odds:
            with _stage_ctx("bookmaker_odds"):
                prefetched_db_by_eid: dict[int, list[_CachedOddsSnapshot]] | None = None
                prefetched_l2_hits: dict[
                    tuple[int, int, str, str], tuple[list[_CachedOddsSnapshot], float]
                ] = {}
                prefetched_l2_checked: set[tuple[int, int, str, str]] = set()
                if page_odds_task is not None:
                    try:
                        (
                            prefetched_db_by_eid,
                            prefetched_l2_hits,
                            prefetched_l2_checked,
                        ) = await page_odds_task
                    except Exception:
                        logger.debug(
                            "unified game read: background page odds wait failed",
                            exc_info=True,
                        )
                        prefetched_db_by_eid = None
                        prefetched_l2_hits = {}
                        prefetched_l2_checked = set()

                if odds_query_ids:
                    cached_snapshots: list[Any] = []
                    miss_cache_keys: dict[int, tuple[tuple[int, int, str, str], int]] = {}
                    prefetched_cache_writes: dict[
                        int, tuple[tuple[int, int, str, str], int, list[_CachedOddsSnapshot]]
                    ] = {}
                    uncached_ids: list[int] = []
                    if use_odds_cache:
                        ev_by_id_pre = {
                            int(e.id): e for e in ev_list if getattr(e, "id", None) is not None
                        }
                        bind_token = _session_bind_token(db)
                        l2_candidates: list[tuple[int, tuple[int, int, str, str], int]] = []
                        for qid in odds_query_ids:
                            policy = _event_odds_cache_policy(
                                ev_by_id_pre.get(qid),
                                clock_now=clock_now,
                                ev_count=len(ev_list),
                                owner_id=owner_by_event_id.get(qid),
                                eid=qid,
                            )
                            if policy is None:
                                if (
                                    prefetched_db_by_eid is not None
                                    and qid in prefetched_db_by_eid
                                ):
                                    cached_snapshots.extend(prefetched_db_by_eid[qid])
                                else:
                                    uncached_ids.append(qid)
                                continue
                            ttl_s, ev_status, sig = policy
                            l1_key = (bind_token, qid, ev_status, sig)
                            hit = _ugr_l1_get(l1_key)
                            if hit is not None:
                                cached_snapshots.extend(hit)
                            elif l1_key in prefetched_l2_hits:
                                l2_rows, l2_remaining_s = prefetched_l2_hits[l1_key]
                                effective_ttl_s = min(float(ttl_s), l2_remaining_s)
                                if effective_ttl_s > 0.0:
                                    _ugr_l1_put(l1_key, l2_rows, effective_ttl_s)
                                cached_snapshots.extend(l2_rows)
                            elif (
                                prefetched_db_by_eid is not None
                                and qid in prefetched_db_by_eid
                            ):
                                pf_rows = prefetched_db_by_eid[qid]
                                cached_snapshots.extend(pf_rows)
                                prefetched_cache_writes[qid] = (l1_key, ttl_s, pf_rows)
                            elif l1_key in prefetched_l2_checked:
                                miss_cache_keys[qid] = (l1_key, ttl_s)
                                uncached_ids.append(qid)
                            else:
                                l2_candidates.append((qid, l1_key, ttl_s))
                        if l2_candidates:
                            l2_hits = await _ugr_l2_mget([k for _, k, _ in l2_candidates])
                            for qid, l1_key, ttl_s in l2_candidates:
                                if l1_key in l2_hits:
                                    l2_rows, l2_remaining_s = l2_hits[l1_key]
                                    effective_ttl_s = min(float(ttl_s), l2_remaining_s)
                                    if effective_ttl_s > 0.0:
                                        _ugr_l1_put(l1_key, l2_rows, effective_ttl_s)
                                    cached_snapshots.extend(l2_rows)
                                else:
                                    miss_cache_keys[qid] = (l1_key, ttl_s)
                                    uncached_ids.append(qid)
                    else:
                        for qid in odds_query_ids:
                            if (
                                prefetched_db_by_eid is not None
                                and qid in prefetched_db_by_eid
                            ):
                                cached_snapshots.extend(prefetched_db_by_eid[qid])
                            else:
                                uncached_ids.append(qid)

                    fetched_snapshots: list[Any] = []
                    fetch_ok = True
                    if uncached_ids:
                        _parallel_engine = (
                            resolve_postgres_async_engine(db)
                            if (
                                unified_odds_parallel_chunks_enabled()
                                and query_fn is default_query_fn
                                and len(ev_list) > 1
                                and len(uncached_ids) >= 12
                            )
                            else None
                        )
                        try:
                            async with _savepoint_ctx(db, fault_tolerant=fault_tolerant_odds):
                                if _parallel_engine is not None:
                                    fetched_snapshots = await _fetch_odds_snapshots_parallel(
                                        db,
                                        uncached_ids,
                                        query_fn,
                                        async_engine=_parallel_engine,
                                    )
                                else:
                                    fetched_snapshots = await _fetch_odds_snapshots(
                                        db,
                                        uncached_ids,
                                        query_fn,
                                        single_event=(len(ev_list) == 1),
                                    )
                        except Exception:
                            if not fault_tolerant_odds:
                                raise
                            logger.exception("unified game read: odds snapshot lookup failed")
                            fetched_snapshots = []
                            fetch_ok = False
                            odds_complete = False

                    to_l2: list[
                        tuple[tuple[int, int, str, str], list[_CachedOddsSnapshot], int]
                    ] = []
                    if use_odds_cache and prefetched_cache_writes:
                        for _qid, (l1_key, ttl_s, pf_rows) in prefetched_cache_writes.items():
                            _ugr_l1_put(l1_key, pf_rows, ttl_s)
                            to_l2.append((l1_key, pf_rows, ttl_s))

                    if fetch_ok:
                        odds_resolved = True
                        if use_odds_cache and miss_cache_keys:
                            fetched_by_eid: dict[int, list[_CachedOddsSnapshot]] = {}
                            for snap in fetched_snapshots:
                                seid = getattr(snap, "event_id", None)
                                if isinstance(seid, int) and seid in miss_cache_keys:
                                    cached_snap = (
                                        snap
                                        if isinstance(snap, _CachedOddsSnapshot)
                                        else _CachedOddsSnapshot.from_orm(snap)
                                    )
                                    fetched_by_eid.setdefault(seid, []).append(cached_snap)
                            for qid, (l1_key, ttl_s) in miss_cache_keys.items():
                                rows_for_q = fetched_by_eid.get(qid, [])
                                _ugr_l1_put(l1_key, rows_for_q, ttl_s)
                                to_l2.append((l1_key, rows_for_q, ttl_s))

                    if to_l2:
                        await _ugr_l2_mset(to_l2)

                    raw_snapshots = (
                        [*cached_snapshots, *fetched_snapshots]
                        if cached_snapshots
                        else fetched_snapshots
                    )

                    if on_stage is not None:
                        on_stage("event_odds_query")

                    if len(ev_list) == 1:
                        eid0 = int(ev_list[0].id)
                        if raw_snapshots:
                            raw_snapshots_by_owner[eid0] = list(raw_snapshots)
                            deduped = _pd_mod.latest_snapshot_for_each_bookmaker(
                                raw_snapshots, eid0
                            )
                            if deduped:
                                latest_snaps_by_owner[eid0] = deduped
                    else:
                        for snap in raw_snapshots:
                            seid = getattr(snap, "event_id", None)
                            if seid is None:
                                continue
                            owner = owner_by_event_id.get(int(seid))
                            if owner is not None:
                                raw_snapshots_by_owner.setdefault(owner, []).append(snap)

                        latest_snaps_by_owner = _pd_mod.group_latest_snapshots_by_event(
                            raw_snapshots, owner_by_event_id
                        )

                    ev_by_id = {int(e.id): e for e in ev_list}
                    for owner_id, snaps in latest_snaps_by_owner.items():
                        ev = ev_by_id.get(owner_id)
                        filtered_snaps = filter_stale_bookmaker_snapshots(
                            snaps,
                            event_status=(ev.status if ev is not None else "scheduled"),
                            commence_time=(ev.commence_time if ev is not None else None),
                        )
                        reversed_bks = detect_reversed_bookmakers(filtered_snaps)
                        agg_snaps = (
                            [s for s in filtered_snaps if s.bookmaker not in reversed_bks]
                            if reversed_bks
                            else filtered_snaps
                        )
                        if not agg_snaps:
                            agg_snaps = filtered_snaps
                        aggregated = aggregate_bookmaker_odds(agg_snaps)
                        if (
                            include_live_projections
                            and ev is not None
                            and _apply_live_line_projection is not None
                            and _event_state_clock is not None
                        ):
                            card = folded_card_map.get(owner_id)
                            bag_for_clock = (
                                card.win_probability_sources
                                if card is not None and card.win_probability_sources is not None
                                else getattr(ev, "win_probability_sources", None)
                            )
                            aggregated = _apply_live_line_projection(
                                aggregated,
                                agg_snaps,
                                now=clock_now,
                                state_changed_at=_event_state_clock(ev, bag_for_clock),
                            )
                        latest_time = max(
                            (
                                s.captured_at
                                for s in filtered_snaps
                                if getattr(s, "captured_at", None)
                            ),
                            default=None,
                        )
                        odds_map[owner_id] = {
                            "snapshots": filtered_snaps,
                            "all_snapshots": snaps,
                            "aggregated": aggregated,
                            "captured_at": latest_time,
                        }
                else:
                    odds_resolved = True
                    if on_stage is not None and ev_list:
                        on_stage("event_odds_query")

            if include_recent_projections:
                with _stage_ctx("recent_lines"):
                    if odds_map:
                        from app.utils.recent_line_readings import (
                            apply_recent_line_projections,
                        )

                        proj_events = [e for e in ev_list if int(e.id) in odds_map]
                        if proj_events:
                            await apply_recent_line_projections(db, proj_events, odds_map)
        elif on_stage is not None and ev_list:
            on_stage("event_odds_query")
    finally:
        if page_odds_task is not None and not page_odds_task.done():
            page_odds_task.cancel()
            with suppress(BaseException):
                await page_odds_task

    if on_stage is not None:
        on_stage("event_odds_aggregate")

    by_id: dict[int, UnifiedGameRead] = {}
    for ev in ev_list:
        eid = int(ev.id)
        card = folded_card_map.get(eid)
        folded_sources = (
            card.win_probability_sources
            if card is not None
            else getattr(ev, "win_probability_sources", None)
        )
        folded_opening = (
            card.opening
            if card is not None
            and (card.opening[0] is not None or card.opening[1] is not None)
            else None
        )
        blend_view = _pd_mod.FoldedBlendView(ev, folded_sources, opening=folded_opening)
        odds_entry = odds_map.get(eid)
        three_way_books: tuple[float, float] | None = None
        bk_count = 0
        if odds_entry and isinstance(odds_entry.get("aggregated"), dict):
            agg = odds_entry["aggregated"]
            bh, ba = agg.get("home_probability"), agg.get("away_probability")
            if bh is not None and ba is not None:
                three_way_books = (float(bh), float(ba))
            bk_count = int(agg.get("bookmaker_count") or 0)
        by_id[eid] = UnifiedGameRead(
            event=ev,
            folded_sources=folded_sources,
            folded_opening=folded_opening,
            blend_view=blend_view,
            blend_fold_revision=revisions_by_id.get(eid),
            absorbed_rows=list(combined_absorbed_by_id.get(eid, ())),
            absorbed_ids=same_orient_ids_by_ev.get(eid, ()),
            latest_raw_snapshots=raw_snapshots_by_owner.get(eid, []),
            latest_snapshots=latest_snaps_by_owner.get(eid, []),
            odds_data=odds_entry,
            three_way_books=three_way_books,
            bookmaker_count=bk_count,
        )

    return UnifiedGameReadBatch(
        events=ev_list,
        by_id=by_id,
        fold_result=fold_result,
        folded_card_map=folded_card_map,
        odds_map=odds_map,
        complete=complete,
        odds_complete=odds_complete,
        odds_resolved=odds_resolved,
    )


def resolve_unified_card_chance(
    read: UnifiedGameRead,
    *,
    sport_key: str | None,
    served_status: str,
) -> UnifiedCardChance:
    """Resolve probabilities, rendered percents, source marks, and book count cleanly."""
    view = read.blend_view
    raw_wps = getattr(view, "win_probability_sources", None)
    if not isinstance(raw_wps, (dict, type(None))):
        view = _pd_mod.FoldedBlendView(view, None, opening=read.folded_opening)
    hero_inputs: list[tuple[str, float]] = []
    hero_method: list[str] = []
    hero = resolve_hero(view, source_inputs=hero_inputs, source_method=hero_method)
    draw_priced = sport_prices_a_draw(sport_key)
    finished = is_finished_status(served_status)

    if finished:
        sc = settled_current_chance(hero, sport_key=sport_key)
        home_mark, away_mark = headline_source_marks(
            view,
            hero,
            hero_inputs,
            method=hero_method[0] if hero_method else None,
        )
        if sc.resolved:
            return UnifiedCardChance(
                home_probability=sc.home_probability,
                away_probability=sc.away_probability,
                draw_probability=sc.draw_probability,
                home_rendered_percent=sc.home_rendered_percent,
                away_rendered_percent=sc.away_rendered_percent,
                draw_rendered_percent=sc.draw_rendered_percent,
                source_mark=home_mark,
                away_source_mark=away_mark,
                hero=hero,
                effective_hero=hero,
                hero_source_inputs=hero_inputs,
                hero_source_method=hero_method,
                bookmaker_count=read.bookmaker_count,
            )
        return UnifiedCardChance(
            home_probability=None,
            away_probability=None,
            draw_probability=None,
            home_rendered_percent=None,
            away_rendered_percent=None,
            draw_rendered_percent=None,
            source_mark=home_mark,
            away_source_mark=away_mark,
            hero=hero,
            effective_hero=hero,
            hero_source_inputs=hero_inputs,
            hero_source_method=hero_method,
            bookmaker_count=read.bookmaker_count,
        )

    effective_hero = hero
    home_prob = hero.home_probability if hero is not None else None
    away_prob = hero.away_probability if hero is not None else None
    draw_prob: float | None = None
    home_pct: int | None = None
    away_pct: int | None = None
    draw_pct: int | None = None
    three_way_tuple: tuple[float, float, float] | None = None

    # Match `get_event` Tier-3 fallback: a live game with `bookmaker_odds` but no
    # valid `win_probability_sources` falls back to its bookmaker consensus.
    if (
        home_prob is None
        and served_status == "live"
        and read.three_way_books is not None
    ):
        home_prob = round(float(read.three_way_books[0]), 6)
        away_prob = round(1.0 - home_prob, 6)

    if draw_priced:
        bh_ba = read.three_way_books
        if (
            bh_ba is None
            and hero is not None
            and hero.source == "opening"
            and getattr(view, "opening_home_probability", None) is not None
            and getattr(view, "opening_away_probability", None) is not None
        ):
            bh_ba = (
                float(view.opening_home_probability),
                float(view.opening_away_probability),
            )
        if bh_ba is not None:
            three_way_tuple = resolve_three_way_probabilities(
                home_prob,
                books_home=bh_ba[0],
                books_away=bh_ba[1],
                sport_key=sport_key,
            )
        if three_way_tuple is not None:
            home_prob, away_prob, draw_prob = three_way_tuple
            home_pct, draw_pct, away_pct = rendered_three_way_percents(
                home_prob, draw_prob, away_prob
            )
        else:
            home_prob = None
            away_prob = None
            draw_prob = None
            effective_hero = None
    elif home_prob is not None:
        away_prob = printable_away(away_prob, home_prob, sport_key)
        away_pct, home_pct = rendered_duel_percents(away_prob, home_prob)

    if hero is None and home_prob is None:
        home_mark = no_source_mark("no_probability")
        away_mark = no_source_mark("no_probability")
    elif effective_hero is None and draw_priced:
        home_mark = no_source_mark("no_probability")
        away_mark = no_source_mark("no_probability")
    else:
        home_mark, away_mark = headline_source_marks(
            view,
            effective_hero,
            hero_inputs,
            method=hero_method[0] if hero_method else None,
            away_available=away_prob is not None,
            three_way_probs=three_way_tuple,
            books_three_way=read.three_way_books,
        )

    return UnifiedCardChance(
        home_probability=home_prob,
        away_probability=away_prob,
        draw_probability=draw_prob,
        home_rendered_percent=home_pct,
        away_rendered_percent=away_pct,
        draw_rendered_percent=draw_pct,
        source_mark=home_mark,
        away_source_mark=away_mark,
        hero=hero,
        effective_hero=effective_hero,
        hero_source_inputs=hero_inputs,
        hero_source_method=hero_method,
        bookmaker_count=read.bookmaker_count,
    )
