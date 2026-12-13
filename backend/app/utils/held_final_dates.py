"""Resolve held game/final dates for futures deadline copy (Call 314).

When a venue stamps a padded month-end or year-end ``resolution_date`` on a
market (e.g. Polymarket 2027-01-01 on a tournament final two days before the
deciding match we already hold in ``events`` or ``containers``), deadline copy
like ``resolves within a month`` lies to the reader. Where our server holds an
earlier date for the game or final that market belongs to, the deadline copy
uses that held date instead, and once that held date has passed the deadline
line stays silent rather than falling back to the padded venue date.

Sources (checked per batch, fault-tolerantly, returning ``datetime`` UTC):
1. ``market.event_id`` -> ``Event.commence_time`` (single-game / prop markets,
   never tier 1-4 or ``field``/season futures).
2. ``EventEdge`` (``contains`` -> ``Container.window_end``) for non-season
   containers (``tournament``, ``award_show``, ``card``, ``draft``, ``series``).
3. ``ContainerProviderAnchor`` -> ``Container.window_end`` for non-season
   containers (matched via ``IN`` on ``provider`` and ``provider_id``).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from sqlalchemy import func, select

logger = logging.getLogger(__name__)

_HELD_DATE_CACHE_TTL_SECONDS = 300.0
_HELD_DATE_CACHE_MAX_ENTRIES = 8192
_CACHE_LOCK = threading.Lock()
# Key: (bind_id, market_id) -> (expires_at_mono, iso_utc_or_none, source_kind_or_none)
_HELD_DATE_CACHE: OrderedDict[tuple[int, int], tuple[float, str | None, str | None]] = OrderedDict()


def clear_held_final_dates_cache() -> None:
    """Clear the per-worker held-date cache (used by unit tests)."""
    with _CACHE_LOCK:
        _HELD_DATE_CACHE.clear()


def _cache_bind_id(db: Any) -> int:
    bind = getattr(db, "bind", None)
    if bind is None:
        sync_session = getattr(db, "sync_session", None)
        bind = getattr(sync_session, "bind", None) if sync_session is not None else None
    return id(bind) if bind is not None else id(db)

_CONTAINER_FINAL_KINDS = frozenset(
    {"tournament", "award_show", "card", "draft", "series"}
)
_SEASON_OR_FIELD_MARKET_TYPES = frozenset(
    {"field", "futures", "championship", "award", "awards", "conference", "division", "season", "outright"}
)
_SINGLE_GAME_DIRECT_MARKET_TYPES = frozenset({"game_prop", "player_prop", "single_game"})
_RESOLVING_SOON_CODES = frozenset(
    {"resolving_soon_1d", "resolving_soon_2d", "resolving_soon_7d", "resolving_soon_30d"}
)


class HeldFinalDatesMap(dict[int, datetime]):
    """``{market_id: earliest_held_utc}`` dict carrying per-source winning counts."""

    def __init__(self, *args: Any, source_counts: Mapping[str, int] | None = None, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.source_counts: dict[str, int] = {
            "game": int((source_counts or {}).get("game", 0)),
            "container": int((source_counts or {}).get("container", 0)),
            "anchor": int((source_counts or {}).get("anchor", 0)),
        }


def _utc(dt: Any) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _allows_direct_event_date(market: Any) -> bool:
    """Reject direct Event.commence_time lookup for tier 1-4 / field futures (#15669)."""
    raw_mtype = _loaded_attr(market, "market_type", None)
    mtype = str(raw_mtype or "").strip().lower()
    if mtype in _SINGLE_GAME_DIRECT_MARKET_TYPES:
        return True
    if mtype in _SEASON_OR_FIELD_MARKET_TYPES:
        return False
    raw_tier = _loaded_attr(market, "market_tier", None)
    if isinstance(raw_tier, int) and not isinstance(raw_tier, bool) and raw_tier in (1, 2, 3, 4):
        return False
    return True


def _loaded_attr(obj: Any, name: str, default: Any = None) -> Any:
    """Read *name* without firing SQLAlchemy lazy/deferred IO on unloaded ORM columns."""
    obj_dict = getattr(obj, "__dict__", None)
    if obj_dict is not None:
        if name in obj_dict:
            return obj_dict[name]
        if "_sa_instance_state" in obj_dict:
            return default
    return getattr(obj, name, default)


async def _safe_query_all(db: Any, stmt: Any, label: str) -> list[Any] | None:
    """Run one read inside a savepoint so missing tables/errors never abort the caller txn."""
    begin_nested = getattr(db, "begin_nested", None)
    try:
        if callable(begin_nested):
            async with begin_nested():
                return list((await db.execute(stmt)).all())
        return list((await db.execute(stmt)).all())
    except Exception:
        logger.debug("held_final_dates %s failed", label, exc_info=True)
        return None


def _market_provider_ids(market: Any) -> tuple[str, list[str]]:
    source = str(_loaded_attr(market, "source", "") or "").strip().lower()
    pids: list[str] = []
    ext = str(_loaded_attr(market, "external_id", "") or "").strip()
    if ext:
        pids.append(ext)
    meta = _loaded_attr(market, "market_metadata", None)
    if isinstance(meta, Mapping):
        for key in ("polymarket_event_id", "kalshi_event_ticker"):
            val = str(meta.get(key) or "").strip()
            if val and val not in pids:
                pids.append(val)
    return source, pids


async def load_held_final_dates(
    db: Any, markets: Sequence[Any]
) -> HeldFinalDatesMap:
    """Return ``HeldFinalDatesMap({market.id: earliest_held_utc_datetime})`` for *markets*."""
    if not markets or not callable(getattr(db, "execute", None)):
        return HeldFinalDatesMap()

    unique_markets: list[tuple[int, Any]] = []
    seen_market_ids: set[int] = set()
    for market in markets:
        mid = _loaded_attr(market, "id", None)
        if not isinstance(mid, int) or isinstance(mid, bool) or mid in seen_market_ids:
            continue
        seen_market_ids.add(mid)
        unique_markets.append((mid, market))

    if not unique_markets:
        return HeldFinalDatesMap()

    bind_id = _cache_bind_id(db)
    now_mono = time.monotonic()
    held: dict[int, datetime] = {}
    winning_source: dict[int, str] = {}
    miss_markets: list[tuple[int, Any]] = []

    with _CACHE_LOCK:
        for mid, market in unique_markets:
            cache_key = (bind_id, mid)
            cached = _HELD_DATE_CACHE.get(cache_key)
            if cached is not None:
                expires_at, iso_dt, src_kind = cached
                if now_mono < expires_at:
                    _HELD_DATE_CACHE.move_to_end(cache_key)
                    if iso_dt is not None:
                        held[mid] = datetime.fromisoformat(iso_dt)
                        if src_kind is not None:
                            winning_source[mid] = src_kind
                    continue
                _HELD_DATE_CACHE.pop(cache_key, None)
            miss_markets.append((mid, market))

    if miss_markets:
        from app.models.models import Container, ContainerProviderAnchor, Event, EventEdge

        miss_ids: list[int] = []
        event_ids: set[int] = set()
        markets_by_event: dict[int, list[int]] = {}
        anchor_pairs: set[tuple[str, str]] = set()
        markets_by_anchor: dict[tuple[str, str], list[int]] = {}

        for mid, market in miss_markets:
            miss_ids.append(mid)
            ev_id = _loaded_attr(market, "event_id", None)
            if isinstance(ev_id, int) and not isinstance(ev_id, bool) and _allows_direct_event_date(market):
                event_ids.add(ev_id)
                markets_by_event.setdefault(ev_id, []).append(mid)

            source, pids = _market_provider_ids(market)
            if source and pids:
                for pid in pids:
                    pair = (source, pid)
                    anchor_pairs.add(pair)
                    markets_by_anchor.setdefault(pair, []).append(mid)

        all_queries_ok = True

        def _record(mid: int, dt: Any, src_kind: str) -> None:
            norm = _utc(dt)
            if norm is None:
                return
            prev = held.get(mid)
            if prev is None or norm < prev:
                held[mid] = norm
                winning_source[mid] = src_kind

        # 1. Direct Event.commence_time via market.event_id (single-game / prop markets)
        if event_ids:
            ev_rows = await _safe_query_all(
                db,
                select(Event.id, Event.commence_time).where(
                    Event.id.in_(sorted(event_ids)),
                    Event.commence_time.isnot(None),
                ),
                "direct event query",
            )
            if ev_rows is None:
                all_queries_ok = False
            elif ev_rows:
                for row in ev_rows:
                    eid = row[0] if isinstance(row, (tuple, list)) else getattr(row, "id", None)
                    dt = row[1] if isinstance(row, (tuple, list)) else getattr(row, "commence_time", None)
                    if isinstance(eid, int):
                        for mid in markets_by_event.get(eid, ()):
                            _record(mid, dt, "game")

        # 2. EventEdge -> Container.window_end
        edge_rows = await _safe_query_all(
            db,
            select(EventEdge.child_id, func.min(Container.window_end))
            .join(Container, Container.id == EventEdge.parent_id)
            .where(
                EventEdge.kind == "contains",
                EventEdge.parent_type == "container",
                EventEdge.child_type == "futures_market",
                EventEdge.child_id.in_(miss_ids),
                Container.kind.in_(sorted(_CONTAINER_FINAL_KINDS)),
                Container.window_end.isnot(None),
            )
            .group_by(EventEdge.child_id),
            "container edge query",
        )
        if edge_rows is None:
            all_queries_ok = False
        elif edge_rows:
            for row in edge_rows:
                mid = row[0] if isinstance(row, (tuple, list)) else getattr(row, "child_id", None)
                dt = row[1] if isinstance(row, (tuple, list)) else None
                if isinstance(mid, int):
                    _record(mid, dt, "container")

        # 3. ContainerProviderAnchor -> Container.window_end (IN filter + exact pair check in Python)
        if anchor_pairs:
            anchor_provs = sorted({prov for prov, _pid in anchor_pairs})
            anchor_pids = sorted({pid for _prov, pid in anchor_pairs})
            anchor_rows = await _safe_query_all(
                db,
                select(
                    ContainerProviderAnchor.provider,
                    ContainerProviderAnchor.provider_id,
                    Container.window_end,
                )
                .join(
                    Container,
                    Container.id == ContainerProviderAnchor.container_id,
                )
                .where(
                    ContainerProviderAnchor.provider.in_(anchor_provs),
                    ContainerProviderAnchor.provider_id.in_(anchor_pids),
                    Container.kind.in_(sorted(_CONTAINER_FINAL_KINDS)),
                    Container.window_end.isnot(None),
                ),
                "anchor query",
            )
            if anchor_rows is None:
                all_queries_ok = False
            elif anchor_rows:
                for row in anchor_rows:
                    prov = row[0] if isinstance(row, (tuple, list)) else getattr(row, "provider", None)
                    pid = row[1] if isinstance(row, (tuple, list)) else getattr(row, "provider_id", None)
                    dt = row[2] if isinstance(row, (tuple, list)) else getattr(row, "window_end", None)
                    if isinstance(prov, str) and isinstance(pid, str) and (prov, pid) in anchor_pairs:
                        for mid in markets_by_anchor.get((prov, pid), ()):
                            _record(mid, dt, "anchor")

        if all_queries_ok:
            expires_at = time.monotonic() + _HELD_DATE_CACHE_TTL_SECONDS
            with _CACHE_LOCK:
                for mid in miss_ids:
                    cache_key = (bind_id, mid)
                    held_dt = held.get(mid)
                    _HELD_DATE_CACHE[cache_key] = (
                        expires_at,
                        held_dt.isoformat() if held_dt is not None else None,
                        winning_source.get(mid),
                    )
                    _HELD_DATE_CACHE.move_to_end(cache_key)
                while len(_HELD_DATE_CACHE) > _HELD_DATE_CACHE_MAX_ENTRIES:
                    _HELD_DATE_CACHE.popitem(last=False)

    counts = {"game": 0, "container": 0, "anchor": 0}
    for src_kind in winning_source.values():
        if src_kind in counts:
            counts[src_kind] += 1

    return HeldFinalDatesMap(held, source_counts=counts)


def effective_copy_resolution_date(
    market_resolution_date: Any,
    held_final_date: datetime | None,
    *,
    now: datetime | None = None,
) -> datetime | None:
    """Use the earlier held game/final date for deadline copy; once past, return it so copy stays silent (Call 314)."""
    venue_dt = _utc(market_resolution_date)
    held_dt = _utc(held_final_date)
    if held_dt is None:
        return venue_dt
    now_dt = _utc(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is not None and held_dt < now_dt:
        # Returning the past held date causes compute_futures_highlight's
        # `copy_days_until_exact >= 0.0` guard to omit all resolving_soon_* codes
        # instead of falling back to a padded venue close date.
        return held_dt
    if venue_dt is None:
        return held_dt
    return held_dt if held_dt < venue_dt else venue_dt


def baseline_resolving_soon_code(
    market_resolution_date: Any,
    now: datetime,
    *,
    outcomes: Sequence[Mapping[str, Any]] | None = None,
    market_name: str | None = None,
) -> str | None:
    """Return the resolving_soon_* reason code that *market_resolution_date* alone produces."""
    from app.utils.ladder_monotonicity import cumulative_ladder_is_dated

    venue_dt = _utc(market_resolution_date)
    if venue_dt is None:
        return None
    now_dt = _utc(now) or now
    days_until = (venue_dt - now_dt).days
    days_until_exact = (venue_dt - now_dt).total_seconds() / 86400.0
    if days_until <= 1:
        if (
            days_until_exact >= 0.0
            and not cumulative_ladder_is_dated(
                list(outcomes or ()), name_key="name", question=market_name or ""
            )
        ):
            return "resolving_soon_1d" if days_until_exact <= 1.0 else "resolving_soon_2d"
        return None
    if days_until <= 30 and days_until_exact <= 30.0:
        return "resolving_soon_7d" if days_until_exact <= 7.0 else "resolving_soon_30d"
    return None


def resolving_soon_code_changed(
    highlight_reasons: Sequence[str],
    market_resolution_date: Any,
    now: datetime,
    *,
    outcomes: Sequence[Mapping[str, Any]] | None = None,
    market_name: str | None = None,
) -> bool:
    """Return True when the held date changed or suppressed the emitted resolving_soon_* code."""
    emitted = next((r for r in highlight_reasons if r in _RESOLVING_SOON_CODES), None)
    baseline = baseline_resolving_soon_code(
        market_resolution_date,
        now,
        outcomes=outcomes,
        market_name=market_name,
    )
    return emitted != baseline
