"""Per-day Sports tab feed helpers (#14515, Ruling 584: B / 593).

Builds a single-day, timezone-bounded game candidate pass that:
- leaves ``GET /api/feed?mode=sports`` (Today) and its prewarmer untouched,
- partitions local calendar days using a strict half-open ``[day_start, day_end)``
  interval on ``Event.commence_time`` so every game sits on one day only,
- scopes to non-esports ``/sports`` categories without Discover's 24h/12h cutoff
  or ``min_score=30`` gate, and
- keeps ``box_score_data`` deferred and duplicate fixtures collapsed via
  ``deduplicated_event_ids``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from typing import Any, Callable, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import defer, selectinload

from app.models import Event, Sport
from app.utils.blank_event_cards import not_a_blank_card
from app.utils.event_completion import EVENT_SUSPENDED
from app.utils.feed_event_candidates import deduplicated_event_ids

SPORTS_DAY_PAST_LIMIT_DAYS = 2
SPORTS_DAY_FUTURE_LIMIT_DAYS = 8
SPORTS_DAY_SAFETY_CAP = 500
SPORTS_DAY_PAST_TTL_SECONDS = 600
SPORTS_DAY_TODAY_TTL_SECONDS = 60
SPORTS_DAY_FUTURE_TTL_SECONDS = 300
SPORTS_DAY_ACTIVE_TTL_SECONDS = SPORTS_DAY_TODAY_TTL_SECONDS

SPORTS_DAY_PREWARM_TIMEZONES = ("America/Los_Angeles", "America/New_York")
SPORTS_DAY_PREWARM_DAY_OFFSETS = (-1, 1, 2, 3)
SPORTS_DAY_FUTURE_PREWARM_MIN_TTL_SECONDS = 150
SPORTS_DAY_PREWARM_SCOPE_KEY = "_sports_day_prewarm_internal"

_SLIM_DROP_EVENT_DATA_KEYS = (
    "win_probability_sources",
    "event_tags",
    "confidence_signals",
)


def escape_like_literal(raw: str) -> str:
    """Escape LIKE/ILIKE wildcards ``\\``, ``%``, and ``_`` so inputs match literally."""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True)
class SportsDayWindow:
    """Resolved UTC query bounds and classification for one local calendar day."""

    day: date
    day_iso: str
    day_kind: str  # "past" | "today" | "future"
    timezone_label: str
    cache_bucket: str
    day_start_utc: datetime
    day_end_utc: datetime


def _resolve_timezone(
    *,
    tz: Optional[str] = None,
    utc_offset_minutes: Optional[int] = None,
) -> tuple[Any, str, str]:
    """Return ``(tzinfo, display_label, cache_bucket)`` or raise ``ValueError``."""
    if utc_offset_minutes is not None:
        offset_val = int(utc_offset_minutes)
        if offset_val < -720 or offset_val > 840:
            raise ValueError("utc_offset_minutes must be between -720 and 840")
        if offset_val % 15 != 0:
            raise ValueError("utc_offset_minutes must be a multiple of 15")

    clean_tz = (tz or "").strip()
    if clean_tz:
        try:
            zi = ZoneInfo(clean_tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone: {clean_tz!r}") from exc
        safe_bucket = clean_tz.replace("/", "_")
        return zi, clean_tz, safe_bucket

    if utc_offset_minutes is not None:
        offset_val = int(utc_offset_minutes)
        offset_tz = timezone(timedelta(minutes=offset_val))
        sign = "+" if offset_val >= 0 else "-"
        abs_m = abs(offset_val)
        label = f"UTC{sign}{abs_m // 60:02d}:{abs_m % 60:02d}"
        return offset_tz, label, f"off_{offset_val}"

    return timezone.utc, "UTC", "UTC"


def resolve_sports_day_window(
    day_str: str,
    *,
    tz: Optional[str] = None,
    utc_offset_minutes: Optional[int] = None,
    now: Optional[datetime] = None,
) -> SportsDayWindow:
    """Resolve ``YYYY-MM-DD`` in the caller's timezone into UTC ``[start, end)`` bounds."""
    clean_day = str(day_str or "").strip()
    try:
        target_date = date.fromisoformat(clean_day)
    except ValueError as err:
        raise ValueError(f"Invalid day format {day_str!r}; expected YYYY-MM-DD") from err

    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    tzinfo, tz_label, cache_bucket = _resolve_timezone(
        tz=tz, utc_offset_minutes=utc_offset_minutes
    )
    client_today = now_utc.astimezone(tzinfo).date()

    min_date = client_today - timedelta(days=SPORTS_DAY_PAST_LIMIT_DAYS)
    max_date = client_today + timedelta(days=SPORTS_DAY_FUTURE_LIMIT_DAYS)
    if target_date < min_date or target_date > max_date:
        raise ValueError(
            f"day {target_date.isoformat()} outside supported window "
            f"[{min_date.isoformat()}, {max_date.isoformat()}]"
        )

    local_start = datetime(
        target_date.year, target_date.month, target_date.day, 0, 0, 0, tzinfo=tzinfo
    )
    next_date = target_date + timedelta(days=1)
    local_end = datetime(
        next_date.year, next_date.month, next_date.day, 0, 0, 0, tzinfo=tzinfo
    )

    if target_date < client_today:
        day_kind = "past"
    elif target_date == client_today:
        day_kind = "today"
    else:
        day_kind = "future"

    return SportsDayWindow(
        day=target_date,
        day_iso=target_date.isoformat(),
        day_kind=day_kind,
        timezone_label=tz_label,
        cache_bucket=cache_bucket,
        day_start_utc=local_start.astimezone(timezone.utc),
        day_end_utc=local_end.astimezone(timezone.utc),
    )


def sports_day_cache_key(
    window: SportsDayWindow,
    *,
    sport_ids: Optional[Sequence[int]] = None,
) -> str:
    """Return Redis + singleflight cache key on resolved UTC bounds and sport IDs."""
    start_ts = int(window.day_start_utc.timestamp())
    end_ts = int(window.day_end_utc.timestamp())
    if sport_ids is None:
        sport_part = "all"
    elif not sport_ids:
        sport_part = "none"
    else:
        ids_csv = "_".join(str(int(sid)) for sid in sorted({int(s) for s in sport_ids}))
        sport_part = f"s_{ids_csv}"
    return f"sports_day:v2:{window.day_kind}:{start_ts}:{end_ts}:{sport_part}"


def sports_day_ttl_seconds(day_kind: str) -> int:
    """Return cache TTL for past vs active today vs future Sports days."""
    if day_kind == "past":
        return SPORTS_DAY_PAST_TTL_SECONDS
    if day_kind == "future":
        return SPORTS_DAY_FUTURE_TTL_SECONDS
    return SPORTS_DAY_TODAY_TTL_SECONDS


def sports_day_where_clauses(
    window: SportsDayWindow,
    *,
    now: datetime,
    sport_filter: Optional[str] = None,
    matching_sport_ids: Optional[list[int]] = None,
) -> list[Any]:
    """Return SQLAlchemy predicates for a single Sports tab day."""
    if window.day_kind == "past":
        statuses: tuple[str, ...] = ("completed", "closed", EVENT_SUSPENDED)
    elif window.day_kind == "future":
        statuses = ("scheduled", "live")
    else:
        statuses = ("live", "scheduled", "completed", "closed", EVENT_SUSPENDED)

    clauses: list[Any] = [
        Event.commence_time >= window.day_start_utc,
        Event.commence_time < window.day_end_utc,
        Event.status.in_(statuses),
        # /sports scopes out esports (#958).
        ~Sport.key.ilike("esports%"),
        or_(Sport.group.is_(None), func.lower(Sport.group) != "esports"),
        not_a_blank_card(now),
    ]
    if matching_sport_ids is not None:
        clauses.append(Event.sport_id.in_(matching_sport_ids))
    elif sport_filter:
        escaped = escape_like_literal(sport_filter.strip())
        clauses.append(Sport.key.ilike(f"%{escaped}%", escape="\\"))
    return clauses


def build_sports_day_candidate_query(
    window: SportsDayWindow,
    *,
    now: datetime,
    sport_filter: Optional[str] = None,
    matching_sport_ids: Optional[list[int]] = None,
    limit: Optional[int] = None,
):
    """Build single-roundtrip SQLAlchemy ``Select`` for one Sports tab day."""
    effective_limit = SPORTS_DAY_SAFETY_CAP if limit is None else int(limit)
    clauses = sports_day_where_clauses(
        window,
        now=now,
        sport_filter=sport_filter,
        matching_sport_ids=matching_sport_ids,
    )
    status_rank = case((Event.status == "live", 0), else_=1)
    importance_rank = case(
        (Event.llm_importance == "championship", 0),
        (Event.llm_importance == "playoff", 1),
        (Event.llm_importance == "marquee", 2),
        (Event.llm_importance == "high", 3),
        else_=4,
    )
    return (
        select(Event)
        .join(Sport, Event.sport_id == Sport.id)
        .options(
            selectinload(Event.sport),
            defer(Event.box_score_data, raiseload=True),
        )
        .where(Event.id.in_(deduplicated_event_ids(clauses)))
        .order_by(
            status_rank.asc(),
            importance_rank.asc(),
            func.coalesce(Event.raw_ei, 0.0).desc(),
            Event.commence_time.asc(),
            Event.id.asc(),
        )
        .limit(effective_limit + 1)
    )


def sort_and_dedupe_sports_day_items(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deduplicate by ``data.id`` and order biggest-first (481: A) with deterministic tiebreakers."""
    seen_ids: set[int] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        data = item.get("data")
        raw_id = data.get("id") if isinstance(data, dict) else None
        try:
            event_id = int(raw_id) if raw_id is not None else None
        except (TypeError, ValueError):
            event_id = None
        if event_id is not None:
            if event_id in seen_ids:
                continue
            seen_ids.add(event_id)
        unique.append(item)

    def _sort_key(item: dict[str, Any]) -> tuple[float, str, int]:
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        score = item.get("score")
        try:
            score_num = float(score) if score is not None else 0.0
        except (TypeError, ValueError):
            score_num = 0.0
        commence = str(data.get("commence_time") or "")
        try:
            eid = int(data.get("id") or 0)
        except (TypeError, ValueError):
            eid = 0
        return (-score_num, commence, eid)

    return sorted(unique, key=_sort_key)


def slim_sports_day_item(item: dict[str, Any]) -> dict[str, Any]:
    """Strip non-row diagnostic blobs; drop prematch_odds only before a game starts."""
    data = item.get("data")
    if isinstance(data, dict):
        for key in _SLIM_DROP_EVENT_DATA_KEYS:
            data.pop(key, None)
        if data.get("status") in ("upcoming", "scheduled"):
            data.pop("prematch_odds", None)
    return item


def publish_sports_day_items(
    items: list[dict[str, Any]],
    publish_fn: Callable[[dict[str, Any]], Any],
) -> list[dict[str, Any]]:
    """Run the shared card publish boundary, slim non-row blobs, then dedupe and rank."""
    for card in items:
        publish_fn(card)
        slim_sports_day_item(card)
    return sort_and_dedupe_sports_day_items(items)


def decode_cached_sports_day_payload(raw: Any) -> Optional[dict[str, Any]]:
    """Decode a cached JSON string/bytes payload from Redis, returning None on corruption."""
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="ignore")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return raw if isinstance(raw, dict) else None


async def count_sports_day_events_for_windows(
    db: Any,
    windows: Sequence[SportsDayWindow],
    *,
    now: datetime,
) -> dict[str, int]:
    """Count non-esports, non-retired candidate timestamps per Sports-day window in one query."""
    if not windows:
        return {}
    from app.utils.event_completion import RETIRED_STATUSES
    from app.utils.proven_duplicates import not_a_proven_duplicate

    min_start = min(w.day_start_utc for w in windows)
    max_end = max(w.day_end_utc for w in windows)
    stmt = (
        select(Event.commence_time)
        .join(Sport, Event.sport_id == Sport.id)
        .where(
            Event.commence_time >= min_start,
            Event.commence_time < max_end,
            Event.status.notin_(list(RETIRED_STATUSES)),
            not_a_proven_duplicate(),
            ~Sport.key.ilike("esports%"),
            or_(Sport.group.is_(None), func.lower(Sport.group) != "esports"),
            not_a_blank_card(now),
        )
    )
    timestamps = (await db.execute(stmt)).scalars().all()
    bounds = [
        (sports_day_cache_key(w), w.day_start_utc, w.day_end_utc) for w in windows
    ]
    counts: dict[str, int] = {key: 0 for key, _, _ in bounds}
    for raw_ct in timestamps:
        if not isinstance(raw_ct, datetime):
            continue
        ct_utc = raw_ct if raw_ct.tzinfo is not None else raw_ct.replace(tzinfo=timezone.utc)
        for key, start_utc, end_utc in bounds:
            if start_utc <= ct_utc < end_utc:
                counts[key] += 1
    return counts


def sports_day_odds_event_id_filter(
    events: Sequence[Any],
    *,
    now: datetime,
) -> set[int]:
    """Return event IDs on a Sports-day page that actually require raw snapshot reads."""
    from app.utils.card_projected_pair import card_projection_wanted
    from app.utils.draw_priced_winner import sport_prices_a_draw
    from app.utils.lifecycle import served_event_status

    needed: set[int] = set()
    for ev in events:
        eid = getattr(ev, "id", None)
        if eid is None:
            continue
        status = getattr(ev, "status", None)
        commence = getattr(ev, "commence_time", None)
        sport = getattr(ev, "sport", None)
        sport_key = getattr(sport, "key", None)
        served_status = served_event_status(status, commence, now)
        if status == "live" or served_status == "live":
            needed.add(int(eid))
            continue
        if status not in ("completed", "closed") and sport_prices_a_draw(sport_key):
            needed.add(int(eid))
            continue
        if card_projection_wanted(served_status, sport_key):
            needed.add(int(eid))
            continue
        wps = getattr(ev, "win_probability_sources", None)
        if (
            isinstance(wps, dict)
            and isinstance(wps.get("betting"), dict)
            and not isinstance(wps.get("betting_book_count"), int)
        ):
            needed.add(int(eid))
    return needed
