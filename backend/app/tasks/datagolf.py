"""
DataGolf prediction model polling tasks.

Two task implementations:
1. _poll_datagolf_markets() — hourly: schedule + pre-tournament preds → FuturesMarket/Outcome/Snapshot
2. _poll_datagolf_live() — every 5 min (Redis-gated): in-play probabilities + leaderboard metadata

Data flow:
  DataGolf /preds/in-play
    → FuturesMarket (source="datagolf", external_id="datagolf:pga:{event_id}:win";
      "datagolf:pga:{event_id}-{year}:win" once an earlier year holds that id, #13985)
      → FuturesOutcome (external_id="dg_{dg_id}", name="Scottie Scheffler")
        → FuturesOddsSnapshot (bookmaker="datagolf_model", probability=0.15)
    → FuturesMarket.market_metadata.leaderboard (pos, score, round, thru per player)
    → FuturesMarket.market_metadata.round_history (round transition timestamps)
"""

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func as sa_func, select, and_, null, or_, update

from app.services.datagolf_api import redact_api_key
from app.tasks.base import get_task_session
from app.utils.datagolf_ids import (  # #13985
    EDITION_DATE_MATCH_WINDOW,
    datagolf_id,
    parse_datagolf_id,
)
from app.utils.futures_rank import rerank_market_field_stmt  # #6598
from app.utils.golf_event_format import is_team_match_play_name  # #7985
from app.utils.market_settlement import SETTLED_STATUS, settled_values
from app.utils.price_change_stamp import price_changed_at_value  # #2024, #4958

logger = logging.getLogger(__name__)

# Market types we create per tournament
MARKET_TYPES = [
    ("win", "championship"),
    ("top_5", "placement"),
    ("top_10", "placement"),
    ("top_20", "placement"),
    ("make_cut", "make_cut"),
]

# Redis key prefix for live tournament detection
LIVE_KEY_PREFIX = "bainluck:datagolf:live"

# #144: schedule window flag — set by the hourly markets poll when TODAY falls
# inside a tournament's [start, end] window. The dedicated in-play beat
# (poll_datagolf_inplay) gates on this (one Redis GET) so it stays near-zero cost
# off-tournament and does NOT depend on poll_all_odds ticking (the L2-66
# piggyback's cadence was bounded by ball-sports poll ticks). TTL 2h so it
# persists between hourly refreshes and clears ~2h after the tournament ends.
INPLAY_WINDOW_KEY = "bainluck:datagolf:active_today"
INPLAY_WINDOW_TTL = 7200

# #7958 — "the in-play beat is writing THIS event's prices, and the write landed".
#
# `LIVE_KEY_PREFIX:{tour}` cannot answer that question and must not be asked it.
# It is set the instant the per-tour in-play endpoint returns a non-empty board,
# BEFORE `_in_play_event_matches` decides whether that board belongs to any of
# our open markets and BEFORE the session commits. When DataGolf serves event A's
# board while our markets are event B — #191's own case, a stale winner's board
# outliving its tournament — the live poll writes NOTHING and still raises the
# flag, and #7935's deferral then stands the hourly poll down too. Zero writers:
# prices and `last_updated` frozen for the length of event B, which is precisely
# the outcome #7935's two-signal design exists to prevent.
#
# So ownership is PUBLISHED, not assumed: this key carries the datagolf event_id
# the live poll actually wrote, written only after the session commits, and
# deleted for any tour that wrote nothing. `_poll_datagolf_markets` defers only
# when it names the same event that poll is about to write.
#
# A separate key deliberately, rather than tightening `LIVE_KEY_PREFIX`: that one
# has two other consumers with different needs — `_golf_inplay_window_active`
# (wakes the beat; must stay generous or play is starved) and
# `_snapshot_leaderboard` (daily, tour-level, does not care which event). Moving
# one flag under three consumers is how a narrow fix becomes a broad outage.
#
# TTL matches LIVE_KEY_PREFIX's 30 min against the hourly poll's 60-min gate, so
# a beat that stops writing releases the board well inside one poll cycle.
INPLAY_OWNER_KEY_PREFIX = "bainluck:datagolf:inplay_owner"
INPLAY_OWNER_TTL = 1800

# #13426: warn once per tournament (not per 90s beat) if an in-play board
# skips every open market on a tour for event mismatch or ambiguity.
INPLAY_SKIP_WARN_KEY_PREFIX = "bainluck:datagolf:inplay_skip_warn"
INPLAY_SKIP_WARN_TTL = 7 * 86400

# Tours to poll — all tours that DataGolf covers
POLL_TOURS = ["pga", "euro", "kft", "opp", "alt"]

# #16615: DataGolf's `get-schedule` endpoint rejects `tour=opp` with HTTP 400.
# Opposite-field PGA Tour events live on the `pga` schedule; `opp` is valid
# only for predictions (`preds/pre-tournament`, `preds/in-play`) and fields.
_SCHEDULE_TOUR_ALIASES = {"opp": "pga"}


def _schedule_tour(tour: str) -> str:
    """Return the tour code accepted by DataGolf's `get-schedule` endpoint (#16615)."""
    return _SCHEDULE_TOUR_ALIASES.get(tour, tour)


def _normalize_event_name(name: str | None) -> str:
    """Lowercase and collapse internal whitespace without stripping qualifiers (#16615)."""
    return " ".join((name or "").lower().split())


def _market_event_name(market_name: str | None) -> str:
    """Extract a market's event name, stripping only a known market-type suffix (#16615).

    Preserves qualifiers such as ``"Aster Cup - Coast - Winner"`` ->
    ``"aster cup - coast"`` while collapsing internal whitespace.
    """
    normalized = _normalize_event_name(market_name)
    for suffix in _MARKET_LABEL_SUFFIXES:
        if normalized.endswith(suffix):
            return normalized[: -len(suffix)].rstrip()
    return normalized


def _match_opp_schedule_event(
    schedule,
    *,
    event_id: str,
    event_name: str,
    now_str: str | None = None,
):
    """Match an ``opp`` prediction payload to its unique row on the ``pga`` schedule (#16615).

    Matches strictly by valid ``event_id`` or exact normalized ``event_name``
    (preserving qualifiers such as ``" - Coast"``). Returns ``None`` when no row
    matches OR when more than one row matches. Never falls back to the first
    open PGA event (which is the marquee event).
    """
    has_id = _has_valid_event_id(event_id)
    target_name = _normalize_event_name(event_name)
    if not has_id and not target_name:
        return None
    matches = []
    for cand in schedule or ():
        if not _has_valid_event_id(cand.event_id):
            continue
        if cand.status == "completed":
            continue
        if now_str and cand.end_date and cand.end_date < now_str:
            continue
        if has_id and str(cand.event_id) != event_id:
            continue
        if target_name and _normalize_event_name(cand.event_name) != target_name:
            continue
        matches.append(cand)
    if len(matches) != 1:
        return None
    return matches[0]

#: Placeholder event IDs returned by upstream schedules must never mint or alias
#: a reusable `datagolf:{tour}:TBD:...` market across unrelated weeks.
_INVALID_EVENT_IDS = frozenset({"", "tbd", "none", "null", "n/a", "na", "unknown"})

#: Edition write grace past `resolution_date`: Sunday 00:00Z + 77h (Wednesday
#: 05:00Z) keeps Monday/Tuesday settlement inside the finished tournament's own
#: week while blocking next week's Thursday–Sunday event from mutating it.
MARKET_WRITE_END_GRACE = timedelta(hours=77)
MARKET_WRITE_TS_END_GRACE = timedelta(hours=53)


def _has_valid_event_id(event_id: str | None) -> bool:
    """True when a DataGolf ``event_id`` identifies a specific tournament."""
    if not event_id:
        return False
    return str(event_id).strip().lower() not in _INVALID_EVENT_IDS


def _to_utc_dt(raw) -> Optional[datetime]:
    """Normalize a datetime or ``YYYY-MM-DD`` schedule string to UTC."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return (
            raw.replace(tzinfo=timezone.utc)
            if raw.tzinfo is None
            else raw.astimezone(timezone.utc)
        )
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        try:
            if len(s) == 10:
                return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            parsed = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return (
                parsed.replace(tzinfo=timezone.utc)
                if parsed.tzinfo is None
                else parsed.astimezone(timezone.utc)
            )
        except ValueError:
            return None
    return None


def _market_write_end_cutoff(market) -> Optional[datetime]:
    """Latest timestamp at which writers may mutate an existing DataGolf market."""
    res_dt = _to_utc_dt(getattr(market, "resolution_date", None))
    if res_dt is None:
        return None
    is_date_only = (
        res_dt.hour == 0
        and res_dt.minute == 0
        and res_dt.second == 0
        and res_dt.microsecond == 0
    )
    return res_dt + (
        MARKET_WRITE_END_GRACE if is_date_only else MARKET_WRITE_TS_END_GRACE
    )


def _is_market_past_end_window(market, now: datetime) -> bool:
    """True once ``now`` passes the market's own tournament-week write cutoff."""
    cutoff = _market_write_end_cutoff(market)
    return cutoff is not None and _to_utc_dt(now) > cutoff


def _is_market_past_last_day(market, now: datetime) -> bool:
    """True once ``now`` passes the market's scheduled final day.

    Date-only ``resolution_date`` values (``00:00Z`` on Sunday) cover the full UTC
    final day until ``+24h`` (Monday ``00:00Z``). After that, only the in-play
    poll may update or settle a weather-extended tournament; the hourly
    pre-tournament poll must never write next-week pre-tournament odds during
    the ``+77h`` settlement grace window.
    """
    res_dt = _to_utc_dt(getattr(market, "resolution_date", None))
    now_utc = _to_utc_dt(now)
    if res_dt is None or now_utc is None:
        return False
    is_date_only = (
        res_dt.hour == 0
        and res_dt.minute == 0
        and res_dt.second == 0
        and res_dt.microsecond == 0
    )
    end_day_end = res_dt + timedelta(hours=24) if is_date_only else res_dt
    return now_utc >= end_day_end


def _market_has_inplay_started(market, now: datetime) -> bool:
    """True when the in-play poll has already recorded live play on this market.

    Bridges overnight/between-round pauses when the in-play endpoint stops
    returning rows and clears ``INPLAY_OWNER_KEY_PREFIX:{tour}``, preventing the
    hourly pre-tournament poll from overwriting Saturday night/overnight leader
    odds with pre-tournament numbers.
    """
    meta = getattr(market, "market_metadata", None)
    if not isinstance(meta, dict):
        return False
    now_utc = _to_utc_dt(now)
    if now_utc is None:
        return False
    commence_dt = _to_utc_dt(getattr(market, "commence_time", None))
    max_allowed = now_utc + timedelta(hours=1)

    lb_dt = _to_utc_dt(meta.get("leaderboard_updated_at"))
    if lb_dt is not None and lb_dt <= max_allowed:
        if commence_dt is None or lb_dt >= commence_dt:
            return True

    round_history = meta.get("round_history")
    if isinstance(round_history, list):
        for item in round_history:
            if not isinstance(item, dict):
                continue
            ts = _to_utc_dt(item.get("timestamp"))
            if ts is not None and ts <= max_allowed:
                if commence_dt is None or ts >= commence_dt:
                    return True
    return False


def _market_belongs_to_current_edition(market, current_event) -> bool:
    """True unless stored dates prove ``market`` belongs to a different edition/year."""
    ev_start = _to_utc_dt(getattr(current_event, "start_date", None))
    ev_end = _to_utc_dt(getattr(current_event, "end_date", None))
    mkt_start = _to_utc_dt(getattr(market, "commence_time", None))
    mkt_end = _to_utc_dt(getattr(market, "resolution_date", None))
    if ev_start is not None and mkt_start is not None:
        if abs((mkt_start - ev_start).days) > EDITION_DATE_MATCH_WINDOW.days:
            return False
    if ev_end is not None and mkt_end is not None:
        if abs((mkt_end - ev_end).days) > EDITION_DATE_MATCH_WINDOW.days:
            return False
    return True


def _edition_cutoff(event) -> datetime | None:
    """A stored row that began before this is an EARLIER year of ``event`` (#13985).

    New Year's Day of the event's year, or three weeks before the event when that comes
    first, so a first-week-of-January tournament whose date moves across the new year is
    still one edition. None when the schedule gives no start date: nothing can be told.
    """
    start = _to_utc_dt(getattr(event, "start_date", None))
    if start is None:
        return None
    return min(start.replace(month=1, day=1), start - EDITION_DATE_MATCH_WINDOW)


def edition_rows(tour: str, event):
    """SQL for the stored rows of ``event`` THIS year: its dated ids, and the plain ones
    unless they are an earlier year's (#13985). `_find_edition_market` is the same rule
    for one row."""
    from app.models.models import FuturesMarket

    plain = FuturesMarket.external_id.like(f"{_external_id(tour, event.event_id, '')}%")
    cutoff = _edition_cutoff(event)
    if cutoff is None:
        return plain
    year = _to_utc_dt(event.start_date).year
    dated = f"{_external_id(tour, event.event_id, '', year)}%"
    began = sa_func.coalesce(
        FuturesMarket.commence_time,
        FuturesMarket.resolution_date,
        FuturesMarket.created_at,
    )
    return or_(FuturesMarket.external_id.like(dated), and_(plain, began >= cutoff))


async def _find_edition_market(session, tour: str, event, market_type: str):
    """``(row, id)``: this YEAR's stored market if there is one, and its id (#13985).

    A new market takes the plain id, as it always has, unless an earlier year's market
    already holds it. Then this year's gets a dated id beside it, and neither writer
    ever sees the old row. A plain row of the same year comes back whatever its dates
    say, so the guards after this still refuse a tournament put off within one year.
    """
    from app.models.models import FuturesMarket

    async def stored(ext_id: str):
        result = await session.execute(
            select(FuturesMarket).where(
                FuturesMarket.source == "datagolf",
                FuturesMarket.external_id == ext_id,
            )
        )
        return result.scalar_one_or_none()

    plain_id = _external_id(tour, event.event_id, market_type)
    cutoff = _edition_cutoff(event)
    if cutoff is None:
        return await stored(plain_id), plain_id

    dated_id = _external_id(
        tour, event.event_id, market_type, _to_utc_dt(event.start_date).year
    )
    market = await stored(dated_id)
    if market is not None:
        return market, dated_id
    market = await stored(plain_id)
    # The same three dates, in the same order, as `edition_rows`.
    began = _to_utc_dt(
        getattr(market, "commence_time", None)
        or getattr(market, "resolution_date", None)
        or getattr(market, "created_at", None)
    )
    if began is not None and began < cutoff:
        return None, dated_id
    return market, plain_id


def _normalize_event_label(name: str | None) -> str:
    return _market_event_name(name)


def _event_names_match_strict(name_a: str | None, name_b: str | None) -> bool:
    """Strict event-name match requiring both sides to be non-empty."""
    a = _normalize_event_label(name_a)
    b = _normalize_event_label(name_b)
    if not a or not b:
        return False
    return a in b or b in a


def _resolve_inplay_ownership(current_event, now_str: str, tour: str, stats: dict) -> bool:
    """Raise ``INPLAY_WINDOW_KEY`` when ``current_event`` is in play and check beat ownership."""
    inplay_owns_prices = False
    try:
        s = current_event.start_date
        e = current_event.end_date or s
        live_str = (current_event.status or "").lower().replace("-", "_")
        event_in_play = bool(
            (s and e and s <= now_str <= e)
            or live_str in ("in_progress", "live", "active")
        )
        if event_in_play:
            from app.tasks.redis_state import get_redis_client

            _redis = get_redis_client()
            _redis.set(INPLAY_WINDOW_KEY, "1", ex=INPLAY_WINDOW_TTL)
            stats["debug"]["inplay_window"] = f"{tour}:{current_event.event_name}"
            inplay_owns_prices = (
                str(current_event.event_id) in _inplay_owned_events(_redis, tour)
            )
    except Exception:
        # Redis hiccup or missing schedule fields falls through to allow writes
        # rather than silencing the tour (#7935).
        logger.debug(
            "DataGolf: in-play ownership check failed for tour=%s", tour, exc_info=True
        )
    if inplay_owns_prices:
        stats["debug"]["inplay_prices_owned_by_beat"] = (
            f"{stats['debug'].get('inplay_prices_owned_by_beat', '')}{tour} "
        )
    return inplay_owns_prices


def _in_play_event_matches(market_name: str | None, in_play_event_name: str | None) -> bool:
    """True if a datagolf market belongs to the in-play event (#191).

    The in-play endpoint is per-TOUR and returns ONE event's board; the live
    poll must only write that board to markets for the SAME event, else the
    current event's leaderboard/probabilities get blasted onto every open
    datagolf:{tour}:% market (The Open got a stale winner's -17 round-4 board two
    days before tee-off). Mirrors routes/playoffs._validate_in_play_data:
    substring match of the in-play event name against the market's event part
    ("The Open Championship - Winner" -> "the open championship"). When the
    in-play event name is unknown, do not block on identity (the future-date
    guard still applies at the call site).
    """
    ip = _normalize_event_name(in_play_event_name)
    if not ip:
        return True
    mkt_event = _market_event_name(market_name)
    if not mkt_event:
        return True
    return ip in mkt_event or mkt_event in ip


def _golf_inplay_window_active(r) -> bool:
    """#144: cheap guard for the dedicated in-play beat — True if a tournament is
    happening (schedule window flag set by the hourly poll) OR a live event flag
    is set by a recent live poll. Redis-only (no API/DB), so dormant off-season
    is one GET + a short key scan."""
    try:
        if r.get(INPLAY_WINDOW_KEY):
            return True
        return any(r.get(f"{LIVE_KEY_PREFIX}:{tour}") for tour in POLL_TOURS)
    except Exception:
        # Never let a Redis hiccup wedge the beat — degrade to "poll" so live
        # play is never starved (the poll itself is cheap when nothing is live).
        return True


def _external_id(
    tour: str, event_id: str, market_type: str, year: int | None = None
) -> str:
    """Build deterministic external_id for DataGolf FuturesMarket."""
    return datagolf_id(tour, event_id, market_type, year)


def _event_id_of(external_id: str | None) -> Optional[str]:
    """DataGolf's own event_id inside one of our market ids, dated or plain (#13985).

    Never our dated form: the in-play payload, the owner key and the first-tee key all
    compare it with the id DataGolf sent.

    Returns None for anything that is not that shape — wrong arity, a foreign
    source, or any empty part — so a malformed id can never be published as an
    owned event (#7958). Publishing garbage would stand the hourly poll down
    against an event that cannot exist, which is the freeze again.
    """
    parsed = parse_datagolf_id(external_id)
    return parsed.event_id if parsed else None


def _per_write_change(previous, prob: float) -> Optional[float]:
    """`probability_change_24h` for one DataGolf price write (#10248, D1).

    The shared per-write meaning every other writer stores: `new - previous`,
    0 included when the poll is unchanged, NULL when there is no previous price
    (a new leg, or a leg coming back from `current_probability = NULL`). The
    dated "today" number is not this — the sweep banks a dated basis for
    DataGolf markets and the reader subtracts it (`dated_movement_points`).

    `is not None`, never `if previous`: 0.0 and 1.0 are real golf prices (a
    graded miss, a won leg), and the falsy idiom in `tasks/futures.py` would
    store NULL after a 0.0 previous price.
    """
    if previous is None:
        return None
    return prob - float(previous)


def _creation_opening(prob: float, commence_time, now: datetime) -> Optional[float]:
    """`opening_probability` for a DataGolf outcome being CREATED now (#1106).

    An opening is the price before the tournament began. An outcome first seen
    after that — a make-cut leg the in-play beat meets after the cut, a player
    the pre-tournament poll meets mid-event — has no opening, so it stores
    NULL and movement reads empty instead of "100% at open, -X% since".

    Judged on WHEN, never on the value: a pre-tournament 0.0 or 1.0 is a real
    price and stays the opening. The line is `commence_time` (00:00 UTC on
    DataGolf's start date), the same one the in-play writer refuses to cross
    and the accuracy page's #5355 opening-timing rule reads. A NULL
    `commence_time` cannot be placed before the start, so it fails closed, as
    #5355 does.
    """
    if commence_time is None or now >= commence_time:
        return None
    return prob


def _inplay_owned_events(r, tour: str) -> set[str]:
    """The datagolf event_ids the in-play beat last COMMITTED prices for (#7958).

    🪤 `get_redis_client()` sets no `decode_responses`, so a real client answers
    with BYTES while every dict-backed test fake answers with `str`. A bare
    `r.get(key) == event_id` is therefore False in production and True under the
    guards: #7935's deferral would silently never fire, the saw-tooth would come
    straight back, and the suite would stay green. Decode once, here, and the
    guards store bytes.

    A set, not a scalar: one tour can carry open markets for two events whose
    names both match the board (duplicate rows, a renamed event). Membership
    answers "is the beat writing THIS event" without having to pick a winner.

    Fail-open on a Redis error, matching every other Redis read on this path —
    an unreadable flag means "nobody owns it", so the hourly poll keeps writing.
    Silence is the worse failure.
    """
    try:
        value = r.get(f"{INPLAY_OWNER_KEY_PREFIX}:{tour}")
    except Exception:
        return set()
    if isinstance(value, (bytes, bytearray)):
        try:
            value = value.decode()
        except UnicodeDecodeError:  # pragma: no cover - defensive
            return set()
    if not value:
        return set()
    return {part for part in str(value).split(",") if part}


def _event_metadata_tour(requested_tour: str, event) -> str:
    """Use DataGolf's event-level tour when provided, otherwise the polled tour."""
    event_tour = getattr(event, "tour", None)
    return event_tour or requested_tour


async def _poll_datagolf_markets() -> dict:
    """Hourly task: sync schedule + pre-tournament predictions."""
    from app.services.datagolf_api import DataGolfAPIService
    from app.models.models import FuturesMarket, FuturesOutcome, FuturesOddsSnapshot

    service = DataGolfAPIService()
    stats = {
        "tours_polled": 0,
        "markets_upserted": 0,
        "outcomes_upserted": 0,
        "snapshots_written": 0,
        # #7935: prices this poll declined to write because the in-play beat
        # owns them (see the deferral block below). A non-zero value during a
        # tournament is the fix working, not a failure.
        "inplay_price_writes_deferred": 0,
        # #11315: markets skipped because they are already resolved (see the
        # guard in the per-market loop). Non-zero after a tournament ends while
        # the schedule still names it current — the guard working.
        "resolved_market_price_writes_refused": 0,
        "debug": {},
    }

    try:
        async with get_task_session() as session:
            # #1076: self-healing restore. DataGolf's schedule STATUS string is
            # unreliable (see the in-play window note below) — a bad "completed"
            # flag (or a colliding event_id prefix) can mark an UPCOMING
            # tournament's markets resolved days before tee-off, which drops the
            # DataGolf model from the live field/blend. Any datagolf market whose
            # resolution_date is still in the future must never be resolved, so
            # flip such rows back to 'open' at the top of each poll. This rescued
            # The Open + NV5 fields (resolution_date 2026-07-19 / -07-26 marked
            # resolved before tee-off). Distinct from #994 (past-market DNP).
            restore_now = datetime.now(timezone.utc)
            restore_result = await session.execute(
                update(FuturesMarket)
                .where(
                    FuturesMarket.source == "datagolf",
                    FuturesMarket.status == "resolved",
                    FuturesMarket.resolution_date.isnot(None),
                    FuturesMarket.resolution_date > restore_now,
                )
                # The stamp is cleared with the status, not left behind. A row
                # that is open again did not settle, and a `settled_at` sitting
                # on an open market would be counted by the link-loss census as
                # a market that left the open population — while it is in it.
                .values(status="open", settled_at=None)
            )
            if restore_result.rowcount:
                await session.commit()
                logger.warning(
                    "DataGolf: restored %d prematurely-resolved future-dated markets "
                    "to open (#1076)",
                    restore_result.rowcount,
                )
                stats["markets_restored"] = restore_result.rowcount

            schedule_cache: dict[str, list] = {}

            async def _get_cached_schedule(tour_code: str) -> list:
                sched_tour = _schedule_tour(tour_code)
                if sched_tour not in schedule_cache:
                    schedule_cache[sched_tour] = await service.get_schedule(tour=sched_tour)
                return schedule_cache[sched_tour]

            for tour in POLL_TOURS:
                try:
                    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

                    if tour == "opp":
                        # #16615: `get-schedule?tour=opp` returns HTTP 400. Fetch `opp`
                        # pre-tournament predictions first, then locate the named event on
                        # the `pga` schedule by id or exact name — never taking the first
                        # open PGA tournament (which is the marquee event).
                        if hasattr(service, "get_pre_tournament_with_info"):
                            players, pre_info = await service.get_pre_tournament_with_info(
                                tour=tour
                            )
                        else:
                            players = await service.get_pre_tournament(tour=tour)
                            pre_info = {}
                        if not players:
                            logger.info("DataGolf: no pre-tournament data for tour=%s", tour)
                            stats["debug"][tour] = "no_pre_tournament_data"
                            continue

                        schedule = await _get_cached_schedule(tour)
                        if not schedule:
                            logger.info("DataGolf: no schedule for tour=%s", tour)
                            stats["debug"][tour] = "no_schedule"
                            continue

                        pre_event_name = str((pre_info or {}).get("event_name") or "").strip()
                        pre_event_id = str((pre_info or {}).get("event_id") or "").strip()
                        current_event = _match_opp_schedule_event(
                            schedule,
                            event_id=pre_event_id,
                            event_name=pre_event_name,
                            now_str=now_str,
                        )
                        if current_event is None:
                            logger.warning(
                                "DataGolf: pre-tournament payload '%s' (%s) does not match "
                                "any open pga schedule event for tour=%s — refusing writes",
                                pre_event_name,
                                pre_event_id,
                                tour,
                            )
                            stats["pre_tournament_event_mismatch"] = (
                                stats.get("pre_tournament_event_mismatch", 0) + 1
                            )
                            continue

                        stats["debug"][f"{tour}_event"] = (
                            f"{current_event.event_name} ({current_event.event_id})"
                        )
                        inplay_owns_prices = _resolve_inplay_ownership(
                            current_event, now_str, tour, stats
                        )
                    else:
                        # 1. Fetch schedule
                        schedule = await _get_cached_schedule(tour)
                        if not schedule:
                            logger.info("DataGolf: no schedule for tour=%s", tour)
                            stats["debug"][tour] = "no_schedule"
                            continue

                        # Find the current/next event (first non-completed event)
                        current_event = None
                        for t in schedule:
                            # Prefer status-based detection (API provides "completed" etc.)
                            if t.status and t.status != "completed":
                                current_event = t
                                break
                            # Fallback: check computed end_date
                            if t.end_date and t.end_date >= now_str:
                                current_event = t
                                break

                        if not current_event:
                            logger.info("DataGolf: no upcoming event for tour=%s", tour)
                            stats["debug"][tour] = f"no_upcoming_event (schedule_count={len(schedule)}, now={now_str})"
                            if schedule:
                                stats["debug"][f"{tour}_last_end_date"] = schedule[-1].end_date
                                stats["debug"][f"{tour}_first_start_date"] = schedule[0].start_date
                                # Sample first event for diagnosis
                                stats["debug"][f"{tour}_sample"] = {
                                    "name": schedule[0].event_name,
                                    "start": schedule[0].start_date,
                                    "end": schedule[0].end_date,
                                    "id": schedule[0].event_id,
                                }
                            continue

                        if not _has_valid_event_id(current_event.event_id):
                            logger.warning(
                                "DataGolf: skipping schedule row with placeholder event_id=%r (%s) for tour=%s",
                                current_event.event_id,
                                current_event.event_name,
                                tour,
                            )
                            stats["invalid_event_id_skipped"] = (
                                stats.get("invalid_event_id_skipped", 0) + 1
                            )
                            continue

                        stats["debug"][f"{tour}_event"] = f"{current_event.event_name} ({current_event.event_id})"

                        # #144 / #7935 / #7958: in-play ownership check per tour.
                        inplay_owns_prices = _resolve_inplay_ownership(
                            current_event, now_str, tour, stats
                        )

                        # 2. Fetch pre-tournament predictions (plus event identity when available)
                        if hasattr(service, "get_pre_tournament_with_info"):
                            players, pre_info = await service.get_pre_tournament_with_info(
                                tour=tour
                            )
                        else:
                            players = await service.get_pre_tournament(tour=tour)
                            pre_info = {}
                        if not players:
                            logger.info("DataGolf: no pre-tournament data for tour=%s", tour)
                            stats["debug"][tour] = "no_pre_tournament_data"
                            continue

                        # Verify payload event identity matches the selected schedule event so
                        # next week's pre-tournament board cannot overwrite last week's
                        # finished market when the schedule status lags.
                        pre_event_name = str((pre_info or {}).get("event_name") or "").strip()
                        pre_event_id = str((pre_info or {}).get("event_id") or "").strip()
                        name_mismatch = bool(
                            pre_event_name
                            and not _event_names_match_strict(
                                current_event.event_name, pre_event_name
                            )
                        )
                        id_mismatch = bool(
                            _has_valid_event_id(pre_event_id)
                            and pre_event_id != str(current_event.event_id)
                        )
                        if name_mismatch or id_mismatch:
                            matched_next = None
                            for cand in schedule:
                                if not _has_valid_event_id(cand.event_id):
                                    continue
                                if cand.status == "completed":
                                    continue
                                if cand.end_date and cand.end_date < now_str:
                                    continue
                                if _has_valid_event_id(pre_event_id) and str(cand.event_id) != pre_event_id:
                                    continue
                                if pre_event_name and not _event_names_match_strict(
                                    cand.event_name, pre_event_name
                                ):
                                    continue
                                matched_next = cand
                                break
                            if matched_next is None:
                                logger.warning(
                                    "DataGolf: pre-tournament payload '%s' (%s) does not match "
                                    "schedule event '%s' (%s) on tour=%s — refusing writes",
                                    pre_event_name,
                                    pre_event_id,
                                    current_event.event_name,
                                    current_event.event_id,
                                    tour,
                                )
                                stats["pre_tournament_event_mismatch"] = (
                                    stats.get("pre_tournament_event_mismatch", 0) + 1
                                )
                                continue
                            current_event = matched_next
                            stats["debug"][f"{tour}_event"] = (
                                f"{current_event.event_name} ({current_event.event_id})"
                            )
                            inplay_owns_prices = _resolve_inplay_ownership(
                                current_event, now_str, tour, stats
                            )

                    # ── #7985: an event's FORMAT decides which markets can exist ──
                    # Every type in MARKET_TYPES presupposes a cut and an
                    # individual champion. A team match-play event — the
                    # Presidents Cup, the Ryder Cup — has neither, so minting
                    # them does not produce mispriced markets, it produces
                    # markets for questions the event cannot answer. Measured on
                    # the Presidents Cup (2026-09-24, Medinah): DataGolf returned
                    # a 132-player field for a 24-player team event and we minted
                    # all five types from it, which put "6.1% Jackson Koivun,
                    # Leader" at the top of /golf's PGA Tour card while Kalshi's
                    # real Team USA 81.5% v Team World 14.5% sat unled in the
                    # same payload.
                    #
                    # Skipped at the MINT, not filtered at the serve, because a
                    # market that cannot be right is not a display problem. The
                    # serve path withholds the rows this guard was too late for;
                    # both read `app/utils/golf_event_format.py` so the class is
                    # defined in one place.
                    #
                    # DELIBERATELY placed AFTER the in-play window block above,
                    # not before it. Moving it earlier would also stop this tour
                    # raising `INPLAY_WINDOW_KEY`, which reads like a free saving
                    # — no markets to write, so why wake the 90s beat — and is
                    # not one: that flag also drives live LEADERBOARD coverage,
                    # and the Presidents Cup is a marquee event whose live scores
                    # a reader wants whether or not we carry a market for it.
                    # This ship is about which markets exist, not about going
                    # dark on the event. The cost of the later placement is one
                    # schedule fetch per beat cycle during a team-event week,
                    # which is the cheaper of the two mistakes.
                    if is_team_match_play_name(current_event.event_name):
                        logger.info(
                            "DataGolf: %s is team match play — minting no "
                            "individual stroke-play markets (tour=%s event=%s)",
                            current_event.event_name, tour, current_event.event_id,
                        )
                        stats["debug"][f"{tour}_team_match_play_skip"] = (
                            f"{current_event.event_name} ({current_event.event_id})"
                        )
                        continue

                    # 3. Upsert FuturesMarket + FuturesOutcome + Snapshot per market type
                    for market_type, category in MARKET_TYPES:
                        market_name = f"{current_event.event_name} - {_market_label(market_type)}"

                        # Upsert market
                        market, ext_id = await _find_edition_market(
                            session, tour, current_event, market_type
                        )

                        poll_now = datetime.now(timezone.utc)
                        if not market:
                            market = FuturesMarket(
                                source="datagolf",
                                external_id=ext_id,
                                name=market_name,
                                category=category,
                                llm_sport_category="golf",
                                status="open",
                                mutually_exclusive=(market_type == "win"),
                            )
                            # Parse dates
                            if current_event.start_date:
                                try:
                                    market.commence_time = datetime.strptime(
                                        current_event.start_date, "%Y-%m-%d"
                                    ).replace(tzinfo=timezone.utc)
                                except ValueError:
                                    pass
                            if current_event.end_date:
                                try:
                                    market.resolution_date = datetime.strptime(
                                        current_event.end_date, "%Y-%m-%d"
                                    ).replace(tzinfo=timezone.utc)
                                except ValueError:
                                    pass
                            session.add(market)
                            await session.flush()
                        else:
                            if not _market_belongs_to_current_edition(
                                market, current_event
                            ) or _is_market_past_end_window(market, poll_now):
                                stats["past_end_market_writes_refused"] = (
                                    stats.get("past_end_market_writes_refused", 0) + 1
                                )
                                continue
                            market.name = market_name  # Update name if changed

                        stats["markets_upserted"] += 1

                        # Initialize metadata if needed
                        if not market.market_metadata:
                            market.market_metadata = {}

                        # Store event info in metadata
                        market.market_metadata = {
                            **market.market_metadata,
                            "datagolf_event_id": current_event.event_id,
                            "course": current_event.course,
                            "tour": _event_metadata_tour(tour, current_event),
                        }

                        # ── #11315: A RESOLVED MARKET TAKES NO PRE-TOURNAMENT PRICE ──
                        # `current_event` is the first schedule row that is not
                        # "completed" OR whose end date is today or later, and
                        # DataGolf's status string lags — so on the final day,
                        # and for as long as the status trails the result, this
                        # poll still selects a tournament that is over. #7935's
                        # deferral cannot stand it down: `inplay_owns_prices`
                        # reads the beat's owner key, which expires with the
                        # live phase. Without this, a settled board took the
                        # hourly pre-tournament field again — a new current
                        # price, a snapshot drawn onto the finished chart, fresh
                        # `last_updated`/`price_changed_at`/24h stamps, and the
                        # withdrawal null-out taking graded legs off the board.
                        #
                        # Per market, on the row's own stored status, and BEFORE
                        # the player loop, because every price write below hangs
                        # off it: the update, the snapshot, the null-out, AND
                        # leg creation — a player first seen now would be born
                        # on a finished board carrying a pre-tournament
                        # `current_probability` (and, with no `is_winner`, an
                        # ungraded member of a graded roster). The re-rank is
                        # skipped with them: #6325 refuses to renumber a settled
                        # board. Name and metadata above are not prices and are
                        # unchanged. A future-dated market resolved by mistake
                        # was already flipped back to open by the #1076 restore
                        # at the top of this poll, so it is written as before.
                        if market.status == SETTLED_STATUS:
                            stats["resolved_market_price_writes_refused"] += 1
                            continue

                        if _is_market_past_last_day(market, poll_now):
                            stats["post_end_pre_tournament_writes_refused"] = (
                                stats.get("post_end_pre_tournament_writes_refused", 0) + 1
                            )
                            continue

                        # Upsert outcomes + snapshots
                        now = datetime.now(timezone.utc)
                        market_inplay_deferred = (
                            inplay_owns_prices or _market_has_inplay_started(market, now)
                        )

                        # Batch-load latest snapshot per outcome for this market
                        # to avoid N+1 per-player dedup queries (~750 → 1 per market).
                        _latest_snap_subq = (
                            select(
                                FuturesOddsSnapshot.outcome_id,
                                sa_func.max(FuturesOddsSnapshot.captured_at).label("max_at"),
                            )
                            .join(FuturesOutcome, FuturesOutcome.id == FuturesOddsSnapshot.outcome_id)
                            .where(
                                FuturesOutcome.market_id == market.id,
                                FuturesOddsSnapshot.bookmaker == "datagolf_model",
                            )
                            .group_by(FuturesOddsSnapshot.outcome_id)
                            .subquery()
                        )
                        _snap_rows = await session.execute(
                            select(FuturesOddsSnapshot)
                            .join(
                                _latest_snap_subq,
                                and_(
                                    FuturesOddsSnapshot.outcome_id == _latest_snap_subq.c.outcome_id,
                                    FuturesOddsSnapshot.captured_at == _latest_snap_subq.c.max_at,
                                ),
                            )
                        )
                        _latest_snaps_by_outcome = {
                            snap.outcome_id: snap
                            for snap in _snap_rows.scalars().all()
                        }

                        for player in players:
                            prob = _get_prob(player, market_type)
                            if prob is None:
                                continue

                            outcome_ext_id = f"dg_{player.dg_id}"

                            # Upsert outcome
                            out_result = await session.execute(
                                select(FuturesOutcome).where(
                                    FuturesOutcome.market_id == market.id,
                                    FuturesOutcome.external_id == outcome_ext_id,
                                )
                            )
                            outcome = out_result.scalar_one_or_none()

                            if not outcome:
                                outcome = FuturesOutcome(
                                    market_id=market.id,
                                    external_id=outcome_ext_id,
                                    name=player.player_name,
                                    current_probability=prob,
                                    # #1106: NULL when created after the
                                    # start — see `_creation_opening`.
                                    opening_probability=_creation_opening(
                                        prob, market.commence_time, now
                                    ),
                                    # 🔴 `null()`, NOT `None`, AND THE
                                    # DIFFERENCE IS THE WHOLE FIX (#4788).
                                    # `is_winner` is `boolean NULL DEFAULT
                                    # false` with a Python-side `default=False`
                                    # as well (models.py:942). On this ORM
                                    # constructor path SQLAlchemy applies that
                                    # Python-side default to any value it reads
                                    # as absent — and it reads an explicit
                                    # `None` as absent — so `is_winner=None`
                                    # here still stores an affirmative graded
                                    # LOSS (CAL-P1004R) on a leg nobody called.
                                    # The model's own annotation says so: the
                                    # default "still fires, including when
                                    # ``None`` is passed explicitly".
                                    # `null()` is a SQL NULL literal, which the
                                    # default cannot override.
                                    # The `pg_insert(...).values()` sites in
                                    # polymarket.py/kalshi.py are Core inserts,
                                    # where `None` DOES mean NULL — do not
                                    # copy this line's `null()` to those, or
                                    # that one's `None` to here.
                                    is_winner=null(),
                                    resolution_source=null(),
                                )
                                session.add(outcome)
                                await session.flush()
                            elif market_inplay_deferred:
                                # #7935: the leg exists and the beat owns its
                                # price — take the name (a rename is not a
                                # price) and leave every price column alone.
                                # `last_updated` goes with the price it dates:
                                # advancing it here would have this poll vouch
                                # for the freshness of a number it did not
                                # write, which is the "we looked" / "it moved"
                                # confusion #4958 exists to keep apart.
                                outcome.name = player.player_name
                                stats["inplay_price_writes_deferred"] += 1
                            else:
                                outcome.name = player.player_name
                                # #4958: `price_changed_at` BEFORE the price, and
                                # the order is cosmetic — PostgreSQL evaluates
                                # every SET expression of one UPDATE against the
                                # OLD row, so the bare column inside the helper
                                # is the price this write is about to replace.
                                # This task wrote 57,103 legs and stamped none of
                                # them: #2024 rolled the shared helper out to
                                # kalshi/polymarket/futures_price_refresh and
                                # DataGolf was not one of the three, so golf
                                # outrights could answer "when did we last look"
                                # and never "when did this price last move".
                                # Assigning a SQL expression to a mapped
                                # attribute is deliberate: the alternative is a
                                # fourth Python copy of the change predicate, and
                                # a copy that drifts does not throw — it just
                                # stops stamping (the helper's own docstring).
                                # #10248 D1: read the previous price before
                                # it is replaced.
                                outcome.probability_change_24h = _per_write_change(
                                    outcome.current_probability, prob
                                )
                                outcome.price_changed_at = price_changed_at_value(
                                    FuturesOutcome.current_probability,
                                    FuturesOutcome.price_changed_at,
                                    prob,
                                )
                                outcome.current_probability = prob
                                outcome.last_updated = now

                            stats["outcomes_upserted"] += 1

                            # Write-time dedup: use batch-loaded latest snapshot
                            #
                            # #7935: not while the beat owns the price. This is
                            # the write that draws the saw-tooth — a new row
                            # every hour at the pre-tournament value, closing
                            # the graded snapshot's `valid_until` on the way
                            # past. A leg born above during play gets its first
                            # snapshot from the beat within 90s.
                            if market_inplay_deferred:
                                continue

                            existing_snap = _latest_snaps_by_outcome.get(outcome.id)

                            if existing_snap and abs(float(existing_snap.probability) - prob) < 0.0001:
                                existing_snap.reading_count += 1
                                existing_snap.valid_until = now
                            else:
                                if existing_snap:
                                    existing_snap.valid_until = now
                                snap = FuturesOddsSnapshot(
                                    outcome_id=outcome.id,
                                    bookmaker="datagolf_model",
                                    probability=prob,
                                    captured_at=now,
                                    reading_count=1,
                                )
                                session.add(snap)
                                stats["snapshots_written"] += 1

                        # Null out stale outcomes: any outcome on this market
                        # that isn't in the fresh player set has withdrawn or
                        # was never in the field. Setting current_probability
                        # to None removes them from the aggregated response —
                        # the /golf route skips None outcomes. This is what
                        # prevents e.g. Anthony Kim from lingering in the
                        # Masters winner odds after DataGolf stops returning
                        # him.
                        #
                        # #7935: also a price write — and the most damaging one
                        # to make from a pre-tournament field during play. A
                        # player the pre-tournament endpoint has stopped
                        # returning (a missed cut, a withdrawal it has dropped)
                        # still has a graded 0.0 the beat wrote, and nulling it
                        # takes the row off the board entirely — the /golf route
                        # skips None outcomes. The beat runs the same null-out
                        # against the board it actually read.
                        stale_nulled = 0
                        stale_rows = []
                        if not market_inplay_deferred:
                            fresh_ext_ids = {f"dg_{p.dg_id}" for p in players}
                            stale_result = await session.execute(
                                select(FuturesOutcome).where(
                                    FuturesOutcome.market_id == market.id,
                                    FuturesOutcome.current_probability.isnot(None),
                                    ~FuturesOutcome.external_id.in_(fresh_ext_ids),
                                )
                            )
                            stale_rows = stale_result.scalars().all()
                        for stale in stale_rows:
                            # #4958: a price GOING AWAY is a price change, and on
                            # this rail it is the only one this write can make —
                            # the same reading kalshi.py's unprice path takes.
                            # The `IS NOT NULL` in the query above means the
                            # helper's comparison is always distinct here, so the
                            # stamp always advances; it is written through the
                            # helper anyway so there is one predicate, not two.
                            stale.price_changed_at = price_changed_at_value(
                                FuturesOutcome.current_probability,
                                FuturesOutcome.price_changed_at,
                                None,
                            )
                            stale.current_probability = None
                            stale.last_updated = now
                            # Same reason as tasks/futures.py' stale zeroing
                            # (CERT-627): the line above refreshes the stamp the
                            # movement window expires on, so the delta has to go
                            # with the price or this row leaves looking fresh and
                            # keeps ranking on /api/futures/movers.
                            stale.probability_change_24h = None
                            stale_nulled += 1
                        if stale_nulled:
                            logger.info(
                                "DataGolf pre-tournament: nulled %d stale outcomes on market %s",
                                stale_nulled, market.id,
                            )

                        # #6598 / CERT-3182. This rail writes
                        # `current_probability` — on the upsert above and again
                        # on the withdrawal just now — and has never written the
                        # column derived from it, so a golf outright board kept
                        # whatever numbering its last full field produced while
                        # the players moved under it. Last, after the null-out,
                        # so the statement sees the finished field.
                        # `session.execute` autoflushes the ORM assignments
                        # above first (gotcha #5 — this rail writes through
                        # attributes, like `tasks/futures.py`).
                        #
                        # #7935 leaves this running even when the prices were
                        # deferred, and that is deliberate: `rank` is a pure
                        # derivation of whatever `current_probability` now
                        # holds, so re-deriving it from the beat's numbers is
                        # the same answer the beat's own re-rank computes. Two
                        # writers of one deterministic function of the same
                        # input cannot disagree, which is exactly what could not
                        # be said of the price.
                        await session.execute(
                            rerank_market_field_stmt(market.id)
                        )

                    # Resolve markets for completed tournaments on this tour.
                    # DataGolf markets carry their own leaderboard metadata, so
                    # completed tournaments go straight to 'resolved' (not
                    # 'closed') — the backfill_winners pipeline only processes
                    # status='resolved'.
                    completed_events = [
                        t for t in schedule
                        if t.status == "completed" and _has_valid_event_id(t.event_id)
                    ]
                    if completed_events:
                        resolved_count = 0
                        # #1076 class guard: never resolve a market dated to end in
                        # the future — DataGolf's status string is unreliable, so a
                        # bad "completed" flag must not resolve an upcoming event.
                        resolve_now = datetime.now(timezone.utc)
                        for completed in completed_events:
                            resolve_result = await session.execute(
                                update(FuturesMarket)
                                .where(
                                    FuturesMarket.source == "datagolf",
                                    edition_rows(tour, completed),
                                    FuturesMarket.status.in_(["open", "closed"]),
                                    or_(
                                        FuturesMarket.resolution_date.is_(None),
                                        FuturesMarket.resolution_date <= resolve_now,
                                    ),
                                )
                                .values(
                                    status="resolved",
                                    **settled_values(FuturesMarket.settled_at),
                                )
                            )
                            resolved_count += resolve_result.rowcount
                        if resolved_count:
                            logger.info(
                                "DataGolf: resolved %d markets for %d completed events on tour=%s",
                                resolved_count, len(completed_events), tour,
                            )
                            stats["markets_resolved"] = stats.get("markets_resolved", 0) + resolved_count

                    stats["tours_polled"] += 1

                except Exception as e:
                    err = redact_api_key(e)  # #10114: httpx errors carry ?key=
                    logger.warning("DataGolf poll error for tour=%s: %s", tour, err)
                    stats["debug"][f"{tour}_error"] = err[:300]
                    continue

    finally:
        await service.close()

    logger.info("DataGolf poll complete: %s", stats)
    return stats


async def _poll_datagolf_live() -> dict:
    """Every-5-min task: fetch in-play probabilities and update leaderboard metadata."""
    from app.services.datagolf_api import DataGolfAPIService
    from app.models.models import FuturesMarket, FuturesOutcome, FuturesOddsSnapshot
    from app.tasks.redis_state import get_redis_client
    from app.utils.golf_live_leaderboard import (
        is_active_resume_play_status,
        is_confirmed_golf_finish,
    )

    service = DataGolfAPIService()
    stats = {"tours_polled": 0, "live_events": 0, "snapshots_written": 0, "skipped": 0}

    # #7958: tour -> the datagolf event_ids this pass actually wrote prices for.
    # Accumulated inside the transaction, published only after it commits.
    wrote_prices_for: dict[str, set[str]] = {}

    try:
        r = get_redis_client()

        async with get_task_session() as session:
            schedule_cache: dict[str, list] = {}

            async def _get_cached_schedule(tour_code: str) -> list:
                sched_tour = _schedule_tour(tour_code)
                if sched_tour not in schedule_cache:
                    schedule_cache[sched_tour] = await service.get_schedule(tour=sched_tour)
                return schedule_cache[sched_tour]

            for tour in POLL_TOURS:
                try:
                    players, in_play_info = await service.get_in_play_with_info(tour=tour)
                    if not players:
                        # No live event — clear live flag
                        r.delete(f"{LIVE_KEY_PREFIX}:{tour}")
                        stats["skipped"] += 1
                        logger.debug("DataGolf live %s: no in-play data returned", tour)

                        # Resolve markets for completed events: if the
                        # schedule shows no active event for this tour but we
                        # still have open DataGolf markets, resolve them.
                        # #16615: for `opp`, only read the `pga` schedule when
                        # an open/closed `datagolf:opp:*` row actually exists.
                        try:
                            if tour == "opp":
                                opp_active = (
                                    await session.execute(
                                        select(FuturesMarket)
                                        .where(
                                            FuturesMarket.source == "datagolf",
                                            FuturesMarket.external_id.like("datagolf:opp:%"),
                                            FuturesMarket.status.in_(["open", "closed"]),
                                        )
                                        .limit(1)
                                    )
                                ).scalar_one_or_none()
                                if opp_active is None:
                                    continue
                            schedule = await _get_cached_schedule(tour)
                            completed_events = [
                                t for t in (schedule or [])
                                if t.status == "completed" and _has_valid_event_id(t.event_id)
                            ]
                            if completed_events:
                                # #1076 class guard: never resolve a future-dated market.
                                resolve_now = datetime.now(timezone.utc)
                                for completed in completed_events:
                                    resolve_result = await session.execute(
                                        update(FuturesMarket)
                                        .where(
                                            FuturesMarket.source == "datagolf",
                                            edition_rows(tour, completed),
                                            FuturesMarket.status.in_(["open", "closed"]),
                                            or_(
                                                FuturesMarket.resolution_date.is_(None),
                                                FuturesMarket.resolution_date <= resolve_now,
                                            ),
                                        )
                                        .values(
                                            status="resolved",
                                            **settled_values(FuturesMarket.settled_at),
                                        )
                                    )
                                    if resolve_result.rowcount:
                                        logger.info(
                                            "DataGolf live: resolved %d stale markets for completed event %s on tour=%s",
                                            resolve_result.rowcount, completed.event_id, tour,
                                        )
                                        stats["markets_resolved"] = stats.get("markets_resolved", 0) + resolve_result.rowcount
                        except Exception as sched_exc:
                            logger.warning("DataGolf live: schedule check failed for tour=%s: %s", tour, sched_exc)

                        continue

                    # Set live flag with 30-min TTL
                    r.set(f"{LIVE_KEY_PREFIX}:{tour}", "1", ex=1800)
                    stats["live_events"] += 1
                    stats[f"{tour}_players"] = len(players)

                    # Find existing OPEN DataGolf markets for this tour.
                    # Only update open markets — closed/completed markets should
                    # not be overwritten with stale data from the next tournament.
                    market_result = await session.execute(
                        select(FuturesMarket).where(
                            FuturesMarket.source == "datagolf",
                            FuturesMarket.external_id.like(f"datagolf:{tour}:%"),
                            FuturesMarket.status == "open",
                        )
                    )
                    markets = market_result.scalars().all()
                    stats[f"{tour}_markets"] = len(markets)

                    # #12740: record when round 1 observably started, once per
                    # event, as golf "Pregame"'s cutoff. Only this in-play event's
                    # markets (named "<event> - <market>") name the event id, so
                    # next week's open markets cannot borrow this week's start.
                    try:
                        from app.utils.golf_first_play import note_first_play

                        _event_name = (in_play_info or {}).get("event_name") or ""
                        _event_name_norm = _normalize_event_name(_event_name)
                        _first_play_ids = {
                            _event_id_of(m.external_id)
                            for m in markets
                            if _event_name_norm
                            and (
                                _market_event_name(m.name) == _event_name_norm
                                if tour == "opp"
                                else (m.name or "").startswith(f"{_event_name} - ")
                            )
                        }
                        _noted = note_first_play(
                            r, tour=tour, event_ids=_first_play_ids, players=players
                        )
                        if _noted:
                            stats[f"{tour}_first_play_noted"] = _noted
                            logger.info(
                                "DataGolf live: round 1 play first seen for %s event(s) %s",
                                tour, _noted,
                            )
                    except Exception as _fp_exc:  # never fail the live poll for it
                        logger.warning("DataGolf live: first-play note failed: %s", _fp_exc)
                    if markets:
                        stats[f"{tour}_market_statuses"] = list({m.status for m in markets})

                    ip_event_name = (in_play_info or {}).get("event_name", "") or ""
                    ip_event_id = str((in_play_info or {}).get("event_id") or "").strip()

                    if not markets:
                        # Auto-create (or reopen) markets from schedule + in-play data
                        logger.info("DataGolf live: no open markets for tour=%s, checking schedule", tour)
                        stats["markets_created"] = 0
                        try:
                            schedule = await _get_cached_schedule(tour)
                            current_event = None
                            if tour == "opp":
                                # #16615: match `opp` strictly by id or exact name on the
                                # `pga` schedule — never fall back to the first open PGA
                                # event (which is the marquee tournament).
                                current_event = _match_opp_schedule_event(
                                    schedule,
                                    event_id=ip_event_id,
                                    event_name=ip_event_name,
                                )
                            elif ip_event_name or _has_valid_event_id(ip_event_id):
                                for t in schedule:
                                    if not _has_valid_event_id(t.event_id):
                                        continue
                                    if t.status == "completed":
                                        continue
                                    if (
                                        _has_valid_event_id(ip_event_id)
                                        and str(t.event_id) != ip_event_id
                                    ):
                                        continue
                                    if ip_event_name and not _event_names_match_strict(
                                        t.event_name, ip_event_name
                                    ):
                                        continue
                                    current_event = t
                                    break
                            else:
                                for t in schedule:
                                    if (
                                        t.status
                                        and t.status != "completed"
                                        and _has_valid_event_id(t.event_id)
                                    ):
                                        current_event = t
                                        break
                            # #7985: same format guard as the hourly poll. This
                            # path matters MORE, not less: it reopens
                            # (`status = "open"`) markets it finds as well as
                            # creating them, so without this it would resurrect
                            # the very Presidents Cup rows the hourly guard
                            # stopped minting, every time the beat found no open
                            # datagolf market for the tour — which, for a team
                            # match-play week, is now always.
                            if current_event and is_team_match_play_name(
                                current_event.event_name
                            ):
                                logger.info(
                                    "DataGolf live: %s is team match play — not "
                                    "creating or reopening individual stroke-play "
                                    "markets (tour=%s)",
                                    current_event.event_name, tour,
                                )
                                current_event = None

                            if current_event:
                                for market_type, category in MARKET_TYPES:
                                    market_name = f"{current_event.event_name} - {_market_label(market_type)}"

                                    market, ext_id = await _find_edition_market(
                                        session, tour, current_event, market_type
                                    )

                                    # #11315: a RESOLVED market is not reopened.
                                    # DataGolf's status string lags the result,
                                    # so `current_event` can be a tournament
                                    # that is already over while the in-play
                                    # endpoint still answers with its board.
                                    # Reopening here put the finished board back
                                    # in the open set the re-query below reads:
                                    # the live writer then priced it again, and
                                    # once the live phase ended the hourly poll
                                    # (whose own guard reads `resolved`) saw an
                                    # OPEN board and wrote the pre-tournament
                                    # field over the final journey. The row is
                                    # left exactly as stored — status, name and
                                    # metadata — so nothing below can reach it.
                                    #
                                    # A future-dated resolved row is the #1076
                                    # class (resolved by mistake before its end
                                    # date) and keeps the reopen it always had;
                                    # the predicate is the complement of the
                                    # #1076 restore's. A `closed` row reopens as
                                    # before.
                                    recovery_now = datetime.now(timezone.utc)
                                    if (
                                        market is not None
                                        and market.status == SETTLED_STATUS
                                        and (
                                            market.resolution_date is None
                                            or market.resolution_date <= recovery_now
                                        )
                                    ):
                                        stats["resolved_market_reopen_refused"] = (
                                            stats.get("resolved_market_reopen_refused", 0) + 1
                                        )
                                        continue

                                    if market is not None and (
                                        _is_market_past_end_window(market, recovery_now)
                                        or not _market_belongs_to_current_edition(
                                            market, current_event
                                        )
                                    ):
                                        stats["past_end_market_reopen_refused"] = (
                                            stats.get("past_end_market_reopen_refused", 0) + 1
                                        )
                                        continue

                                    if market:
                                        market.status = "open"
                                        market.name = market_name
                                    else:
                                        market = FuturesMarket(
                                            source="datagolf",
                                            external_id=ext_id,
                                            name=market_name,
                                            category=category,
                                            llm_sport_category="golf",
                                            status="open",
                                            mutually_exclusive=(market_type == "win"),
                                        )
                                        if current_event.start_date:
                                            try:
                                                market.commence_time = datetime.strptime(
                                                    current_event.start_date, "%Y-%m-%d"
                                                ).replace(tzinfo=timezone.utc)
                                            except ValueError:
                                                pass
                                        if current_event.end_date:
                                            try:
                                                market.resolution_date = datetime.strptime(
                                                    current_event.end_date, "%Y-%m-%d"
                                                ).replace(tzinfo=timezone.utc)
                                            except ValueError:
                                                pass
                                        session.add(market)
                                        stats["markets_created"] += 1

                                    market.market_metadata = {
                                        **(market.market_metadata or {}),
                                        "datagolf_event_id": current_event.event_id,
                                        "course": current_event.course,
                                        "tour": _event_metadata_tour(tour, current_event),
                                    }
                                await session.flush()
                                # Re-query to get all open markets
                                market_result = await session.execute(
                                    select(FuturesMarket).where(
                                        FuturesMarket.source == "datagolf",
                                        FuturesMarket.external_id.like(f"datagolf:{tour}:%"),
                                        FuturesMarket.status == "open",
                                    )
                                )
                                markets = market_result.scalars().all()
                            else:
                                logger.info("DataGolf live: no current event in schedule for tour=%s", tour)
                                continue
                        except Exception as create_exc:
                            logger.warning("DataGolf live: market creation failed for tour=%s: %s", tour, create_exc)
                            continue

                    now = datetime.now(timezone.utc)

                    # Detect round transitions for round_history metadata
                    current_round = players[0].current_round if players else None

                    # #191 guard: the in-play endpoint is per-TOUR and returns ONE
                    # event's board. Without an identity check the current event's
                    # leaderboard + live probs get blasted onto EVERY open
                    # datagolf:{tour}:% market — including future majors. This put
                    # Tom Kim @ 1.0 (a stale winner's board) onto The Open two days
                    # before tee-off, and the hourly pre-tournament poll's correct
                    # probs were clobbered ~40s later on every cycle. Mirror
                    # routes/playoffs._validate_in_play_data: only write to markets
                    # for the in-play event, never to a tournament that has not
                    # started (commence_time in the future), and never to a market
                    # whose own tournament window has already ended.
                    open_event_names = {
                        _normalize_event_label(m.name)
                        for m in markets
                        if _normalize_event_label(m.name)
                    }
                    ip_event_name_norm = _normalize_event_name(ip_event_name)
                    ip_has_valid_id = _has_valid_event_id(ip_event_id)
                    opp_name_event_ids: set[str] = set()
                    if tour == "opp" and ip_event_name_norm and not ip_has_valid_id:
                        for m in markets:
                            if m.commence_time and m.commence_time > now:
                                continue
                            if _is_market_past_end_window(m, now):
                                continue
                            if _market_event_name(m.name) == ip_event_name_norm:
                                eid = _event_id_of(m.external_id)
                                if eid:
                                    opp_name_event_ids.add(str(eid))
                    written_markets: list = []
                    tour_skipped_mismatch = 0
                    tour_skipped_ambiguous = 0

                    for market in markets:
                        market_type = market.external_id.rsplit(":", 1)[-1]  # "win", "top_5", etc.

                        # A tournament that hasn't started can have no in-play data.
                        if market.commence_time and market.commence_time > now:
                            stats["skipped_future"] = stats.get("skipped_future", 0) + 1
                            continue

                        # A tournament whose edition week is already over must not
                        # receive next week's in-play board even if still open.
                        if _is_market_past_end_window(market, now):
                            stats["skipped_past_end"] = stats.get("skipped_past_end", 0) + 1
                            continue

                        mkt_event_id = _event_id_of(market.external_id)
                        if tour == "opp":
                            # #16615: refuse unidentified or ambiguous `opp` live boards,
                            # and match strictly by event_id and/or exact normalized name
                            # (preserving qualifiers and collapsing internal whitespace).
                            if not ip_has_valid_id and not ip_event_name_norm:
                                stats["skipped_ambiguous_event"] = (
                                    stats.get("skipped_ambiguous_event", 0) + 1
                                )
                                tour_skipped_ambiguous += 1
                                continue
                            if not ip_has_valid_id and len(opp_name_event_ids) > 1:
                                stats["skipped_ambiguous_event"] = (
                                    stats.get("skipped_ambiguous_event", 0) + 1
                                )
                                tour_skipped_ambiguous += 1
                                continue
                            if (
                                ip_has_valid_id
                                and mkt_event_id
                                and str(ip_event_id) != str(mkt_event_id)
                            ):
                                stats["skipped_event_mismatch"] = (
                                    stats.get("skipped_event_mismatch", 0) + 1
                                )
                                tour_skipped_mismatch += 1
                                continue
                            if (
                                ip_event_name_norm
                                and _market_event_name(market.name) != ip_event_name_norm
                            ):
                                stats["skipped_event_mismatch"] = (
                                    stats.get("skipped_event_mismatch", 0) + 1
                                )
                                tour_skipped_mismatch += 1
                                continue
                        else:
                            # When the in-play feed omits event_name while multiple open
                            # events share this tour, fail closed instead of guessing.
                            if not ip_event_name and len(open_event_names) > 1:
                                stats["skipped_ambiguous_event"] = (
                                    stats.get("skipped_ambiguous_event", 0) + 1
                                )
                                tour_skipped_ambiguous += 1
                                continue

                            # Match explicit payload event_id when supplied upstream.
                            if (
                                ip_has_valid_id
                                and mkt_event_id
                                and str(ip_event_id) != str(mkt_event_id)
                            ):
                                stats["skipped_event_mismatch"] = (
                                    stats.get("skipped_event_mismatch", 0) + 1
                                )
                                tour_skipped_mismatch += 1
                                continue

                            # Only write to markets belonging to the in-play event.
                            if not _in_play_event_matches(market.name, ip_event_name):
                                stats["skipped_event_mismatch"] = (
                                    stats.get("skipped_event_mismatch", 0) + 1
                                )
                                tour_skipped_mismatch += 1
                                continue

                        written_markets.append(market)

                        # Update round_history in metadata
                        if current_round and market.market_metadata:
                            round_history = market.market_metadata.get("round_history", [])
                            if not round_history or round_history[-1].get("round") != current_round:
                                round_history.append({
                                    "round": current_round,
                                    "timestamp": now.isoformat(),
                                    "label": f"R{current_round}",
                                })
                                market.market_metadata = {**market.market_metadata, "round_history": round_history}

                        # Build leaderboard from in-play data (#16769: preserve optional
                        # finish probabilities and cut status as explicit None when absent).
                        leaderboard = []
                        for player in players:
                            entry = {
                                "dg_id": player.dg_id,
                                "name": player.player_name,
                                "position": player.position,
                                "total_score": player.total_score,
                                "today_score": player.today_score,
                                "thru": player.thru,
                                "current_round": player.current_round,
                                "is_cut": getattr(player, "is_cut", None),
                                "win": player.win,
                                "top_5": player.top_5,
                                "top_10": player.top_10,
                                "top_20": player.top_20,
                                "make_cut": player.make_cut,
                            }
                            leaderboard.append(entry)

                        info_dict = in_play_info if isinstance(in_play_info, dict) else {}
                        raw_cut_score = None
                        for cut_key in (
                            "cut_line_score",
                            "projected_cut_score",
                            "projected_cut",
                            "cut_line",
                            "cut_score",
                            "projected_cut_line",
                        ):
                            if info_dict.get(cut_key) is not None:
                                raw_cut_score = info_dict.get(cut_key)
                                break
                        raw_play_status = info_dict.get("play_status") or info_dict.get("status")
                        is_delayed_flag = info_dict.get("is_delayed")
                        if raw_play_status is None and is_delayed_flag is True:
                            raw_play_status = "delayed"
                        live_meta_update: dict = {
                            "leaderboard": leaderboard,
                            # L2-66: honest freshness stamp for the event-page live
                            # leaderboard "as of Xs ago" chip / stale detection.
                            "leaderboard_updated_at": now.isoformat(),
                        }
                        if current_round is not None:
                            live_meta_update["current_round"] = current_round
                        elif info_dict.get("current_round") is not None:
                            live_meta_update["current_round"] = info_dict.get("current_round")
                        if raw_cut_score is not None:
                            live_meta_update["cut_line_score"] = raw_cut_score
                            if info_dict.get("cut_line_status") is not None:
                                live_meta_update["cut_line_status"] = info_dict.get("cut_line_status")
                        if isinstance(is_delayed_flag, bool):
                            live_meta_update["is_delayed"] = is_delayed_flag
                        if raw_play_status is not None:
                            live_meta_update["play_status"] = raw_play_status
                        if info_dict.get("delay_reason") is not None:
                            live_meta_update["delay_reason"] = info_dict.get("delay_reason")

                        merged_meta = {
                            **(market.market_metadata or {}),
                            **live_meta_update,
                        }
                        # Explicit resume (is_delayed=false) OR an active/in-play status
                        # without is_delayed=true clears any carried-over delay flag and
                        # stale delay reason instead of preserving prior poll metadata (#16769).
                        explicit_resume = (is_delayed_flag is False) or (
                            is_delayed_flag is None
                            and is_active_resume_play_status(raw_play_status)
                        )
                        if explicit_resume:
                            merged_meta["is_delayed"] = False
                            if raw_play_status is None:
                                merged_meta.pop("play_status", None)
                            if info_dict.get("delay_reason") is None:
                                merged_meta.pop("delay_reason", None)
                        market.market_metadata = merged_meta

                        # Update outcomes + write snapshots.
                        # Allow prob=0.0 (eliminated) and prob=1.0 (winner) — these are
                        # valid final-round states. Only skip if prob is truly unavailable.
                        players_written = 0
                        players_skipped_none = 0
                        for player in players:
                            prob = _get_prob(player, market_type)
                            if prob is None:
                                players_skipped_none += 1
                                continue
                            players_written += 1

                            outcome_ext_id = f"dg_{player.dg_id}"

                            out_result = await session.execute(
                                select(FuturesOutcome).where(
                                    FuturesOutcome.market_id == market.id,
                                    FuturesOutcome.external_id == outcome_ext_id,
                                )
                            )
                            outcome = out_result.scalar_one_or_none()

                            if not outcome:
                                outcome = FuturesOutcome(
                                    market_id=market.id,
                                    external_id=outcome_ext_id,
                                    name=player.player_name,
                                    current_probability=prob,
                                    # #1106: always after the start here
                                    # (future markets are skipped above).
                                    opening_probability=_creation_opening(
                                        prob, market.commence_time, now
                                    ),
                                    # `null()`, NOT `None` — an explicit `None`
                                    # on this ORM path stores a graded LOSS.
                                    # Full note at the outright-market creation
                                    # site earlier in this file (#4788).
                                    is_winner=null(),
                                    resolution_source=null(),
                                )
                                session.add(outcome)
                                await session.flush()
                            else:
                                # #10248 D1, the pre-tournament poll's rule.
                                outcome.probability_change_24h = _per_write_change(
                                    outcome.current_probability, prob
                                )
                                # #4958, same shape and same reason as the
                                # pre-tournament poll's update branch above.
                                outcome.price_changed_at = price_changed_at_value(
                                    FuturesOutcome.current_probability,
                                    FuturesOutcome.price_changed_at,
                                    prob,
                                )
                                outcome.current_probability = prob
                                outcome.last_updated = now

                            # Write-time dedup
                            last_snap = await session.execute(
                                select(FuturesOddsSnapshot)
                                .where(
                                    FuturesOddsSnapshot.outcome_id == outcome.id,
                                    FuturesOddsSnapshot.bookmaker == "datagolf_model",
                                )
                                .order_by(FuturesOddsSnapshot.captured_at.desc())
                                .limit(1)
                            )
                            existing_snap = last_snap.scalar_one_or_none()

                            if existing_snap and abs(float(existing_snap.probability) - prob) < 0.0001:
                                existing_snap.reading_count += 1
                                existing_snap.valid_until = now
                            else:
                                if existing_snap:
                                    existing_snap.valid_until = now
                                snap = FuturesOddsSnapshot(
                                    outcome_id=outcome.id,
                                    bookmaker="datagolf_model",
                                    probability=prob,
                                    captured_at=now,
                                    reading_count=1,
                                )
                                session.add(snap)
                                stats["snapshots_written"] += 1

                        if players_written > 0:
                            # #7958: ownership is claimed by WRITING, not by the
                            # endpoint answering. Recorded here — past the
                            # future-date guard and past `_in_play_event_matches`
                            # — and published only once this transaction commits.
                            written_event_id = _event_id_of(market.external_id)
                            if written_event_id:
                                wrote_prices_for.setdefault(tour, set()).add(
                                    written_event_id
                                )

                        if players_written > 0 or players_skipped_none > 0:
                            logger.info(
                                "DataGolf live %s market %s: %d players written, %d skipped (None prob)",
                                tour, market_type, players_written, players_skipped_none,
                            )

                        # Null out stale outcomes missing a live price on this tick so
                        # card/detail views never mix an earlier reading with a current one
                        # (#16769). Keep the full field list when players_written == 0 so
                        # secondary markets absent from this payload are not wiped.
                        fresh_ext_ids = (
                            {
                                f"dg_{p.dg_id}"
                                for p in players
                                if _get_prob(p, market_type) is not None
                            }
                            if players_written > 0
                            else {f"dg_{p.dg_id}" for p in players}
                        )
                        stale_result = await session.execute(
                            select(FuturesOutcome).where(
                                FuturesOutcome.market_id == market.id,
                                FuturesOutcome.current_probability.isnot(None),
                                ~FuturesOutcome.external_id.in_(fresh_ext_ids),
                            )
                        )
                        stale_nulled = 0
                        for stale in stale_result.scalars().all():
                            # #4958, the unprice arm — see the pre-tournament
                            # poll's stale loop for why a vanished price stamps.
                            stale.price_changed_at = price_changed_at_value(
                                FuturesOutcome.current_probability,
                                FuturesOutcome.price_changed_at,
                                None,
                            )
                            stale.current_probability = None
                            stale.last_updated = now
                            # Same reason as tasks/futures.py' stale zeroing
                            # (CERT-627): the line above refreshes the stamp the
                            # movement window expires on, so the delta has to go
                            # with the price or this row leaves looking fresh and
                            # keeps ranking on /api/futures/movers.
                            stale.probability_change_24h = None
                            stale_nulled += 1
                        if stale_nulled:
                            logger.info(
                                "DataGolf live: nulled %d stale outcomes on market %s",
                                stale_nulled, market.id,
                            )

                        # #6598 / CERT-3182 — the live arm's copy, and the arm
                        # that needs it most: in-play probabilities cross
                        # constantly, so this is where a leaderboard prints the
                        # overnight leader still badged #1. Same placement and
                        # same reasoning as the pre-tournament poll above.
                        await session.execute(
                            rerank_market_field_stmt(market.id)
                        )

                    if not written_markets and (tour_skipped_mismatch or tour_skipped_ambiguous):
                        warn_ident = (
                            str(ip_event_id).strip()
                            if _has_valid_event_id(ip_event_id)
                            else (_normalize_event_label(ip_event_name) or "ambiguous")
                        )
                        warn_key = f"{INPLAY_SKIP_WARN_KEY_PREFIX}:{tour}:{warn_ident}"
                        should_warn = True
                        try:
                            if r.get(warn_key):
                                should_warn = False
                            else:
                                r.set(warn_key, "1", ex=INPLAY_SKIP_WARN_TTL)
                        except Exception:
                            logger.debug(
                                "DataGolf live: skip-warn dedupe unavailable for tour=%s",
                                tour,
                                exc_info=True,
                            )
                        if should_warn:
                            logger.warning(
                                "DataGolf live wrote 0/%d open markets on tour=%s "
                                "(payload event_id=%r event_name=%r; "
                                "skipped_event_mismatch=%d skipped_ambiguous_event=%d; "
                                "open_markets=%s)",
                                len(markets),
                                tour,
                                ip_event_id,
                                ip_event_name,
                                tour_skipped_mismatch,
                                tour_skipped_ambiguous,
                                sorted({m.external_id for m in markets})[:6],
                            )

                    # Detect tournament completion strictly on raw unrounded win probs:
                    # every player must have an explicit 0.0 or 1.0 and one must be 1.0.
                    # Omitted values, all-zero fields, and near-finish values like
                    # 0.9996/0.0004 must never close an undecided market (#16769).
                    raw_win_probs = [_get_prob(p, "win") for p in players]
                    if is_confirmed_golf_finish(raw_win_probs):
                        resolved = 0
                        skipped_future = 0
                        for market in written_markets:
                            if market.status == "open":
                                # #1076 class guard: a market dated to end in the
                                # future must never be resolved even if the live
                                # field looks settled (guards against a stale/next
                                # event's all-0/1 field bleeding onto upcoming
                                # markets). Log + skip.
                                if market.resolution_date and market.resolution_date > now:
                                    skipped_future += 1
                                    continue
                                market.status = "resolved"
                                # LINKLOSS-02: the transition timestamp, kept
                                # at the first observation. The live poll can
                                # see the same completed field on consecutive
                                # ticks.
                                if market.settled_at is None:
                                    market.settled_at = now
                                resolved += 1
                        if skipped_future:
                            logger.warning(
                                "DataGolf live: skipped resolving %d future-dated markets "
                                "on tour=%s (#1076)",
                                skipped_future, tour,
                            )
                        if resolved:
                            logger.info(
                                "DataGolf live: tournament completed on tour=%s, resolved %d markets",
                                tour, resolved,
                            )
                            stats["markets_resolved"] = stats.get("markets_resolved", 0) + resolved

                    stats["tours_polled"] += 1

                except Exception as e:
                    logger.warning(
                        "DataGolf live poll error for tour=%s: %s", tour, redact_api_key(e)
                    )
                    continue

        # #7958 — PUBLISH OWNERSHIP, AFTER THE COMMIT.
        #
        # Outside the `async with`, so `get_task_session()` has committed: a pass
        # whose writes rolled back never claims the board, and the hourly poll
        # keeps writing rather than standing down for a transaction that did not
        # land. Every tour that wrote nothing is CLEARED here rather than left to
        # age out — a stale board can keep the endpoint answering for days, and a
        # 30-minute lie is 30 minutes of a frozen leaderboard.
        #
        # Best-effort by design: if Redis is unreachable the keys simply do not
        # move, `_inplay_owned_events` reads nothing or reads a value that expires
        # inside the hour, and both roads lead to the hourly poll writing.
        #
        # If the TRANSACTION itself raises this block is skipped entirely, so a
        # previous pass's ownership stands until its TTL. That is the deliberate
        # direction to fail in, and not the same trade as above: clearing here
        # would hand the board back to the hourly poll on a transient error and
        # let it stamp a pre-tournament price over a graded one — #7935's
        # saw-tooth, which corrupts stored history permanently. Holding costs at
        # most one skipped hourly cycle and self-heals on the next 90s beat.
        for tour in POLL_TOURS:
            owned = wrote_prices_for.get(tour)
            try:
                if owned:
                    r.set(
                        f"{INPLAY_OWNER_KEY_PREFIX}:{tour}",
                        ",".join(sorted(owned)),
                        ex=INPLAY_OWNER_TTL,
                    )
                else:
                    r.delete(f"{INPLAY_OWNER_KEY_PREFIX}:{tour}")
            except Exception as owner_exc:
                logger.warning(
                    "DataGolf live: could not publish in-play ownership for "
                    "tour=%s: %s",
                    tour, owner_exc,
                )
        stats["inplay_owned"] = {
            tour: sorted(ids) for tour, ids in wrote_prices_for.items()
        }

    finally:
        await service.close()

    # L2-66 in-play cadence: when a tournament is live, shorten the 5-min piggyback
    # gate (set in poll_all_odds) to ~75s so the next realtime tick re-polls
    # DataGolf — the freshness bar wants sub-minute-feeling during play. Off-play
    # the default 5-min gate stands. Kept here (not the shared beat in __init__)
    # deliberately; effective cadence is bounded by the poll_all_odds tick rate.
    try:
        if stats.get("live_events", 0) > 0:
            get_redis_client().set("bainluck:datagolf_live_gate", "1", ex=75)
    except Exception:
        pass

    logger.info("DataGolf live poll complete: %s", stats)
    return stats


async def _warm_tournament_pages_after_live_poll(stats: dict, redis_client) -> list[str]:
    """Refresh Redis/L0 per-tournament detail cache on live or settling ticks (#13436)."""
    if os.getenv("GOLF_TOURNAMENT_CACHE_WARM_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return []
    if not (stats.get("live_events", 0) > 0 or stats.get("markets_resolved", 0) > 0):
        return []
    from app.routes.golf import warm_golf_tournament_pages
    from app.tasks.base import get_task_session

    async def _run() -> list[str]:
        async with get_task_session() as warm_db:
            return await warm_golf_tournament_pages(
                warm_db,
                only_live=(stats.get("markets_resolved", 0) == 0),
                redis_client=redis_client,
            )

    return await asyncio.wait_for(_run(), timeout=15.0)


async def _poll_datagolf_inplay() -> dict:
    """#144: dedicated in-play golf poll, driven by its own ~90s beat.

    Runs the full live poll ONLY when a tournament window is active (the schedule
    window flag set by the hourly poll, or a live flag from a recent poll), so
    off-tournament it costs a single Redis check. This decouples golf live
    cadence from poll_all_odds, whose tick rate is bounded by live ball-sports —
    which throttled the L2-66 piggyback to ~5min in the summer golf-only window
    and failed the sub-minute freshness bar during play.
    """
    from app.tasks.redis_state import get_redis_client

    r = get_redis_client()
    if not _golf_inplay_window_active(r):
        return {"skipped": "no_active_tournament_window"}
    result = await _poll_datagolf_live()
    try:
        warmed = await _warm_tournament_pages_after_live_poll(result, r)
        if warmed:
            result["warmed_tournament_slugs"] = warmed
    except Exception as warm_exc:
        logger.debug("Golf tournament detail warm skipped/failed: %s", warm_exc)
    # Suppress the redundant 5-min poll_all_odds piggyback while this dedicated
    # beat is driving cadence (the piggyback sets this key with nx=True, so it
    # skips while the key exists). Keeps us from double-polling get_in_play.
    try:
        r.set("bainluck:datagolf_live_gate", "1", ex=75)
    except Exception:
        pass
    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _market_label(market_type: str) -> str:
    """Human-readable label for a market type."""
    labels = {
        "win": "Winner",
        "top_5": "Top 5 Finish",
        "top_10": "Top 10 Finish",
        "top_20": "Top 20 Finish",
        "make_cut": "Make the Cut",
    }
    return labels.get(market_type, market_type.title())


_MARKET_LABEL_SUFFIXES: tuple[str, ...] = tuple(
    f" - {_market_label(mt).lower()}" for mt, _ in MARKET_TYPES
)


def _get_prob(player, market_type: str) -> Optional[float]:
    """Extract the probability for a market type from a DataGolfPlayer."""
    mapping = {
        "win": player.win,
        "top_5": player.top_5,
        "top_10": player.top_10,
        "top_20": player.top_20,
        "make_cut": player.make_cut,
    }
    return mapping.get(market_type)


# ---------------------------------------------------------------------------
# Start-of-day leaderboard snapshot
# ---------------------------------------------------------------------------

async def _snapshot_leaderboard() -> dict:
    """Snapshot current leaderboard positions + probabilities for "today" deltas.

    Called once per day at ~6am ET (10/11 UTC). For each active tour with a
    live event, stores the full leaderboard in golf_leaderboard_snapshots so
    the /leaderboard endpoint can compute position_change and win_prob_change.
    """
    from app.services.datagolf_api import DataGolfAPIService
    from app.models.models import GolfLeaderboardSnapshot
    from app.tasks.redis_state import get_redis_client

    service = DataGolfAPIService()
    stats = {"tours_checked": 0, "snapshots_created": 0, "skipped": 0}

    try:
        r = get_redis_client()

        async with get_task_session() as session:
            for tour in POLL_TOURS:
                stats["tours_checked"] += 1

                # Only snapshot tours with a live event
                is_live = r.get(f"{LIVE_KEY_PREFIX}:{tour}")
                if not is_live:
                    stats["skipped"] += 1
                    continue

                try:
                    players, info = await service.get_in_play_with_info(tour)
                    if not players:
                        stats["skipped"] += 1
                        continue

                    # Build snapshot data
                    now = datetime.now(timezone.utc)
                    snapshot_data = []
                    for p in players:
                        snapshot_data.append({
                            "player_name": p.player_name,
                            "dg_id": p.dg_id,
                            "position": p.position,
                            "total_score": p.total_score,
                            "today_score": p.today_score,
                            "thru": p.thru,
                            "current_round": p.current_round,
                            "win_prob": round(p.win * 100, 1) if p.win else 0.0,
                            "top_5_prob": round(p.top_5 * 100, 1) if p.top_5 else None,
                            "top_10_prob": round(p.top_10 * 100, 1) if p.top_10 else None,
                        })

                    # Use today's date (in ET) for the snapshot_date
                    # ET is UTC-5 in winter, UTC-4 in summer
                    from zoneinfo import ZoneInfo
                    et_now = now.astimezone(ZoneInfo("America/New_York"))
                    snapshot_date = et_now.replace(hour=0, minute=0, second=0, microsecond=0)

                    # Check if we already have a snapshot for today
                    from sqlalchemy import select as sa_select
                    existing = await session.execute(
                        sa_select(GolfLeaderboardSnapshot).where(
                            GolfLeaderboardSnapshot.tour == tour,
                            GolfLeaderboardSnapshot.snapshot_date == snapshot_date,
                            GolfLeaderboardSnapshot.snapshot_type == "start_of_day",
                        )
                    )
                    if existing.scalar_one_or_none():
                        logger.info("Leaderboard snapshot already exists for tour=%s date=%s", tour, snapshot_date.date())
                        continue

                    snap = GolfLeaderboardSnapshot(
                        tour=tour,
                        event_name=info.get("event_name", "Unknown"),
                        snapshot_date=snapshot_date,
                        snapshot_type="start_of_day",
                        data=snapshot_data,
                    )
                    session.add(snap)
                    await session.flush()
                    stats["snapshots_created"] += 1
                    logger.info(
                        "Leaderboard snapshot created: tour=%s event=%s players=%d",
                        tour, info.get("event_name"), len(snapshot_data),
                    )

                except Exception as e:
                    logger.error(
                        "Leaderboard snapshot error for tour=%s: %s", tour, redact_api_key(e)
                    )
                    continue
                finally:
                    await asyncio.sleep(1.5)

    finally:
        await service.close()

    logger.info("Leaderboard snapshot complete: %s", stats)
    return stats
