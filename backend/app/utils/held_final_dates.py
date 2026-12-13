"""Resolve held game/final dates for futures deadline copy (Call 314).

When a venue stamps a padded month-end or year-end ``resolution_date`` on a
market (e.g. Polymarket 2027-01-01 on the 2026 NBA Cup winner two days before
the final game we already hold in ``events``), deadline copy like
``resolves within a month`` lies to the reader. Where our server holds an
earlier date for the game or final that market belongs to, the deadline copy
uses that held date instead.

Sources (checked per batch, fault-tolerantly, returning ``datetime`` UTC):
1. ``market.event_id`` -> ``Event.commence_time``
2. ``EventEdge`` (``contains`` -> ``Container.window_end``) and
   ``ContainerProviderAnchor`` -> ``Container.window_end`` for non-season
   containers (``tournament``, ``award_show``, ``card``, ``draft``, ``series``)
3. Dated final schedule groups (``container_machinery._SCHEDULE_GROUPS``)
   matched to ceremony listings (``AWARDS_EDITION_LISTINGS``) or the NBA Cup
   trophy family when the edition matches.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from sqlalchemy import and_, func, or_, select

logger = logging.getLogger(__name__)

_CONTAINER_FINAL_KINDS = frozenset(
    {"tournament", "award_show", "card", "draft", "series"}
)
_NBA_CUP_NAME_RE = re.compile(
    r"\b(?:nba\s+cup|pro\s+basketball\s+cup)\b", re.IGNORECASE
)
_EDITION_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_SCHEDULE_GROUP_CACHE_TTL_S = 300.0
_SCHEDULE_GROUP_CACHE: dict[tuple[int, str], tuple[float, datetime | None]] = {}


def _utc(dt: Any) -> datetime | None:
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


_SEASON_OR_FIELD_MARKET_TYPES = frozenset(
    {"field", "futures", "championship", "award", "awards", "conference", "division", "season", "outright"}
)
_SINGLE_GAME_DIRECT_MARKET_TYPES = frozenset({"game_prop", "player_prop", "single_game"})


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


def _reset_cache_for_tests() -> None:
    _SCHEDULE_GROUP_CACHE.clear()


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


def _is_nba_cup_2026_market(market: Any) -> bool:
    name = str(_loaded_attr(market, "name", "") or "")
    ext = str(_loaded_attr(market, "external_id", "") or "").upper()
    source, pids = _market_provider_ids(market)

    from app.utils.event_awards import awards_edition_provider_keys

    cup_keys = set(awards_edition_provider_keys("nba-cup", 2026))
    for pid in pids:
        if (source, pid) in cup_keys:
            return True

    if ext.startswith("KXNBACUP") or _NBA_CUP_NAME_RE.search(name):
        years = {int(y) for y in _EDITION_YEAR_RE.findall(name)}
        if not years or 2026 in years:
            return True
    return False


async def _load_schedule_group_final_date(
    db: Any, session_id: int, group_key: str
) -> datetime | None:
    from app.models.models import Event, Sport
    from app.utils.container_machinery import _SCHEDULE_GROUPS

    spec = _SCHEDULE_GROUPS.get(group_key)
    if spec is None:
        return None
    sport_key, fixture_keys = spec
    if not fixture_keys:
        return None

    mono_now = time.monotonic()
    if session_id != 0:
        cached = _SCHEDULE_GROUP_CACHE.get((session_id, group_key))
        if cached is not None and mono_now < cached[0]:
            return cached[1]

    rows = await _safe_query_all(
        db,
        select(Event.commence_time)
        .join(Sport, Sport.id == Event.sport_id)
        .where(
            Sport.key == sport_key,
            Event.espn_id.in_(list(fixture_keys)),
            Event.commence_time.isnot(None),
        ),
        f"schedule group query ({group_key})",
    )
    if rows is None:
        return None

    dates = [_utc(getattr(r, "commence_time", r[0] if isinstance(r, (tuple, list)) else None)) for r in rows]
    valid = [d for d in dates if d is not None]
    result = max(valid) if valid else None
    if session_id != 0:
        _SCHEDULE_GROUP_CACHE[(session_id, group_key)] = (
            mono_now + _SCHEDULE_GROUP_CACHE_TTL_S,
            result,
        )
    return result


async def load_held_final_dates(
    db: Any, markets: Sequence[Any]
) -> dict[int, datetime]:
    """Return ``{market.id: earliest_held_utc_datetime}`` for *markets*."""
    from app.models.models import Container, ContainerProviderAnchor, Event, EventEdge
    from app.utils.unified_game_read import _session_bind_token

    if not markets or not callable(getattr(db, "execute", None)):
        return {}

    market_ids: list[int] = []
    event_ids: set[int] = set()
    markets_by_event: dict[int, list[int]] = {}
    anchor_pairs: set[tuple[str, str]] = set()
    markets_by_anchor: dict[tuple[str, str], list[int]] = {}
    nba_cup_mids: list[int] = []

    for market in markets:
        mid = _loaded_attr(market, "id", None)
        if not isinstance(mid, int) or isinstance(mid, bool):
            continue
        market_ids.append(mid)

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

        if _is_nba_cup_2026_market(market):
            nba_cup_mids.append(mid)

    if not market_ids:
        return {}

    held: dict[int, datetime] = {}

    def _record(mid: int, dt: Any) -> None:
        norm = _utc(dt)
        if norm is None:
            return
        prev = held.get(mid)
        if prev is None or norm < prev:
            held[mid] = norm

    # 1. Direct Event.commence_time via market.event_id
    if event_ids:
        ev_rows = await _safe_query_all(
            db,
            select(Event.id, Event.commence_time).where(
                Event.id.in_(sorted(event_ids)),
                Event.commence_time.isnot(None),
            ),
            "direct event query",
        )
        if ev_rows:
            for row in ev_rows:
                eid = row[0] if isinstance(row, (tuple, list)) else getattr(row, "id", None)
                dt = row[1] if isinstance(row, (tuple, list)) else getattr(row, "commence_time", None)
                if isinstance(eid, int):
                    for mid in markets_by_event.get(eid, ()):
                        _record(mid, dt)

    # 2. EventEdge -> Container.window_end
    edge_rows = await _safe_query_all(
        db,
        select(EventEdge.child_id, func.min(Container.window_end))
        .join(Container, Container.id == EventEdge.parent_id)
        .where(
            EventEdge.kind == "contains",
            EventEdge.parent_type == "container",
            EventEdge.child_type == "futures_market",
            EventEdge.child_id.in_(market_ids),
            Container.kind.in_(sorted(_CONTAINER_FINAL_KINDS)),
            Container.window_end.isnot(None),
        )
        .group_by(EventEdge.child_id),
        "container edge query",
    )
    if edge_rows:
        for row in edge_rows:
            mid = row[0] if isinstance(row, (tuple, list)) else getattr(row, "child_id", None)
            dt = row[1] if isinstance(row, (tuple, list)) else None
            if isinstance(mid, int):
                _record(mid, dt)

    # 3. ContainerProviderAnchor -> Container.window_end
    if anchor_pairs:
        pair_clauses = [
            and_(
                ContainerProviderAnchor.provider == prov,
                ContainerProviderAnchor.provider_id == pid,
            )
            for prov, pid in sorted(anchor_pairs)
        ]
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
                or_(*pair_clauses),
                Container.kind.in_(sorted(_CONTAINER_FINAL_KINDS)),
                Container.window_end.isnot(None),
            ),
            "anchor query",
        )
        if anchor_rows:
            for row in anchor_rows:
                prov = row[0] if isinstance(row, (tuple, list)) else getattr(row, "provider", None)
                pid = row[1] if isinstance(row, (tuple, list)) else getattr(row, "provider_id", None)
                dt = row[2] if isinstance(row, (tuple, list)) else getattr(row, "window_end", None)
                if isinstance(prov, str) and isinstance(pid, str):
                    for mid in markets_by_anchor.get((prov, pid), ()):
                        _record(mid, dt)

    # 4. Dated final schedule group (`nba-cup-final-2026`)
    if nba_cup_mids:
        session_id = _session_bind_token(db)
        cup_dt = await _load_schedule_group_final_date(
            db, session_id, "nba-cup-final-2026"
        )
        if cup_dt is not None:
            for mid in nba_cup_mids:
                _record(mid, cup_dt)

    return held


def effective_copy_resolution_date(
    market_resolution_date: Any,
    held_final_date: datetime | None,
    *,
    now: datetime | None = None,
) -> datetime | None:
    """Use the earlier upcoming held game/final date for deadline copy when available (Call 314)."""
    venue_dt = _utc(market_resolution_date)
    held_dt = _utc(held_final_date)
    if held_dt is None:
        return venue_dt
    now_dt = _utc(now) if now is not None else datetime.now(timezone.utc)
    if now_dt is not None and held_dt < now_dt:
        return venue_dt
    if venue_dt is None:
        return held_dt
    return held_dt if held_dt < venue_dt else venue_dt
