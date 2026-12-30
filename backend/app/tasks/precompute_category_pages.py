"""Precompute category page responses and cache in Redis.

The politics, entertainment, economics, and weather endpoints query
FuturesMarket with eagerly-loaded outcomes, run classification/grouping,
and build cross-source comparisons. On production data volumes this
exceeds Heroku's 30-second request timeout.

This task runs every hour to pre-warm Redis caches.  The route handlers
read from cache first and only fall back to a live query when the cache
is missing.
"""

import contextlib
import contextvars
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

_PREWARM_PENDING_MACH_BASES_VAR: contextvars.ContextVar[dict[str, dict] | None] = (
    contextvars.ContextVar("_PREWARM_PENDING_MACH_BASES_VAR", default=None)
)
_PREWARM_MACHINERY_SNAPSHOT_CACHE_VAR: contextvars.ContextVar[dict[Any, Any] | None] = (
    contextvars.ContextVar("_PREWARM_MACHINERY_SNAPSHOT_CACHE_VAR", default=None)
)
_PREWARM_MACHINERY_CONCURRENCY_VAR: contextvars.ContextVar[int | None] = (
    contextvars.ContextVar("_PREWARM_MACHINERY_CONCURRENCY_VAR", default=None)
)
_PREWARM_MACHINERY_WALL_BUDGET_VAR: contextvars.ContextVar[bool] = (
    contextvars.ContextVar("_PREWARM_MACHINERY_WALL_BUDGET_VAR", default=False)
)
_PREWARM_STANDING_WALL_BUDGET_VAR: contextvars.ContextVar[bool] = (
    contextvars.ContextVar("_PREWARM_STANDING_WALL_BUDGET_VAR", default=False)
)
_PREWARM_DERIVED_SIBLINGS_VAR: contextvars.ContextVar[
    tuple[list[dict[str, Any]], dict[str, dict[str, Any]]] | None
] = contextvars.ContextVar("_PREWARM_DERIVED_SIBLINGS_VAR", default=None)
_PREWARM_MACHINERY_SKIP_TRICKLE_VAR: contextvars.ContextVar[bool] = (
    contextvars.ContextVar("_PREWARM_MACHINERY_SKIP_TRICKLE_VAR", default=False)
)
_LAST_SPORTS_DAY_PREWARM_RESULT: contextvars.ContextVar[dict[str, Any] | None] = (
    contextvars.ContextVar("_LAST_SPORTS_DAY_PREWARM_RESULT", default=None)
)

#: Redis cooldown for non-live machinery slugs that timed out in the 30s trickle
#: (#13445 Option 1): sits out ~6 realtime passes (180s > 120s main pass) so a
#: >4s slug stops re-occupying the head of `proactive_due` every 30s while the
#: 2-minute main 27-set job still refreshes it without consulting this cooldown.
MACHINERY_TRICKLE_COOLDOWN_PREFIX = "bainluck:roundup:machinery:trickle_cooldown:"
MACHINERY_TRICKLE_COOLDOWN_TTL_S = 180

#: Outer wall grace past ``FEED_LIVE_REPUBLISH_BUDGET_S`` (20 s + 0.5 s = 20.5 s),
#: strictly below Celery's ``_LIVE_PREWARM_SOFT_LIMIT_S`` (24 s) so a stalled
#: build, session close, or roundup wave cancels cleanly with 3.5 s of unwind
#: headroom instead of tripping ``SoftTimeLimitExceeded`` (#14183).
_LIVE_PREWARM_PASS_WALL_GRACE_S = 0.5


def _redis_mget_safe(rc: Any, keys: list[str]) -> list[Any] | None:
    """Batch-read Redis keys only when ``type(rc)`` genuinely defines ``mget``."""
    if rc is None or not keys:
        return [] if not keys else None
    if not callable(getattr(type(rc), "mget", None)):
        return None
    try:
        vals = rc.mget(keys)
    except Exception:
        logger.debug("Redis MGET failed; falling back to per-key reads", exc_info=True)
        return None
    if not isinstance(vals, (list, tuple)) or len(vals) != len(keys):
        return None
    return list(vals)


def _redis_exists_batch(rc: Any, keys: list[str]) -> dict[str, bool]:
    """Batch-probe Redis key existence via one pipeline when supported (#14183)."""
    if rc is None or not keys:
        return {}
    unique_keys = list(dict.fromkeys(keys))
    if len(unique_keys) > 1 and callable(getattr(type(rc), "pipeline", None)):
        try:
            pipe = rc.pipeline(transaction=False)
            if pipe is not None and callable(getattr(type(pipe), "exists", None)):
                for key in unique_keys:
                    pipe.exists(key)
                vals = pipe.execute()
                if isinstance(vals, (list, tuple)) and len(vals) == len(unique_keys):
                    return {k: bool(v) for k, v in zip(unique_keys, vals)}
        except Exception:
            logger.debug("Redis EXISTS pipeline failed; falling back sequentially", exc_info=True)
    out: dict[str, bool] = {}
    for key in unique_keys:
        try:
            out[key] = bool(rc.exists(key))
        except Exception:
            logger.debug("shape-absence probe failed for %s", key, exc_info=True)
    return out


def _redis_setex_batch(rc: Any, entries: list[tuple[str, int, str]]) -> None:
    """Write ``(key, ttl, value)`` pairs via one pipeline when genuinely supported."""
    if rc is None or not entries:
        return
    if callable(getattr(type(rc), "pipeline", None)):
        try:
            pipe = rc.pipeline(transaction=False)
            if pipe is not None and callable(getattr(type(pipe), "setex", None)):
                for key, ttl_s, value in entries:
                    pipe.setex(key, ttl_s, value)
                pipe.execute()
                return
        except Exception:
            logger.debug("Redis SETEX pipeline failed; falling back sequentially", exc_info=True)
    for key, ttl_s, value in entries:
        rc.setex(key, ttl_s, value)

# Redis key prefix and TTL (2 hours — task runs every 1h, so there's overlap)
CACHE_PREFIX = "bainluck:category:"
CACHE_TTL = 7200
STALE_CACHE_TTL = 86400  # 24 hours — served when primary cache is cold


def _record_rendered_market_ids(rc, page: str, *payloads) -> None:
    """#10320: record which futures markets this page just published.

    ``refresh_stale_futures_prices`` re-prices these by id. Before this, no
    Kalshi price path reached a category-page card: on 2026-10-03 /politics
    showed a question Kalshi had settled YES a week earlier at 25%. Written from
    the payload just cached, by the writer that built it, so it cannot disagree
    with what a reader is served. Never raises: a failure here must not cost the
    page its cache.
    """
    try:
        from app.utils.category_served_markets import (
            market_ids_in_category_payload,
            record_category_served_market_ids,
        )

        record_category_served_market_ids(
            rc, page, market_ids_in_category_payload(*payloads)
        )
    except Exception:
        logger.debug("category served-ids record failed for %s", page, exc_info=True)


def _record_grid_market_ids(rc, slug: str, payload) -> None:
    """#11251: record which futures markets this championship grid just published.

    The grids had no price path for an existing Polymarket row past the poll's
    newest-2,000 window. On 2026-10-19 seven of the eight Polymarket NFL division
    markets on `/playoffs/nfl` had not been written since 10-16 16:37Z: the
    sweep's value arm orders by volume and its Polymarket wall ran out above
    them, and the sunk-event rotation laps far-dated rows about every 2.5 days.
    The Division column blends that mark, so a 2.5-day-old 75.5% moved it.
    Publishing under the category key puts the grid's markets on the sweep's
    category-page arm (by id, its own clock). Never raises: a failure here must
    not cost the league its warm.
    """
    try:
        from app.utils.category_served_markets import (
            PLAYOFF_GRID_PAGE_PREFIX,
            market_ids_in_playoff_grid,
            record_category_served_market_ids,
        )

        record_category_served_market_ids(
            rc, f"{PLAYOFF_GRID_PAGE_PREFIX}{slug}", market_ids_in_playoff_grid(payload)
        )
    except Exception:
        logger.debug("grid served-ids record failed for %s", slug, exc_info=True)


async def _precompute_politics():
    """Build the politics response and cache it.

    Writes the ``:stale`` mirror alongside the primary key, as entertainment and
    economics already did. Politics was the one page in the family missing it, so
    a lapsed 2h primary key had nothing behind it and every visitor paid the full
    rebuild — 10.4s here on 2026-08-09 against a 294ms cache hit (#1607).

    Also records per-stage wall times into the run report, so the dominant stage
    of that rebuild is attributable from the admin rail instead of guessed. This
    build is the same code the request path falls back to, so timing it here times
    the user's worst case.
    """
    from app.tasks.base import get_task_session
    from app.tasks.redis_state import get_redis_client
    from app.routes.politics import get_politics

    stage_ms: dict = {}
    async with get_task_session() as db:
        response = await get_politics(db, stage_ms=stage_ms)

    rc = get_redis_client()
    payload = json.dumps(response, default=str)
    rc.set(f"{CACHE_PREFIX}politics", payload, ex=CACHE_TTL)
    rc.set(f"{CACHE_PREFIX}politics:stale", payload, ex=STALE_CACHE_TTL)
    _record_rendered_market_ids(rc, "politics", response)
    total = response.get("total_markets", 0)
    logger.info(
        "Cached politics category page (%d markets) stages=%s", total, stage_ms
    )
    return {"total_markets": total, "stage_ms": stage_ms}


async def _precompute_entertainment():
    """Build the entertainment response and cache it."""
    from app.tasks.base import get_task_session
    from app.tasks.redis_state import get_redis_client
    from app.routes.entertainment import get_entertainment

    async with get_task_session() as db:
        response = await get_entertainment(db)

    rc = get_redis_client()
    payload = json.dumps(response, default=str)
    rc.set(f"{CACHE_PREFIX}entertainment", payload, ex=CACHE_TTL)
    rc.set(f"{CACHE_PREFIX}entertainment:stale", payload, ex=STALE_CACHE_TTL)
    _record_rendered_market_ids(rc, "entertainment", response)
    logger.info("Cached entertainment category page (%d markets)", response.get("total_markets", 0))
    return response.get("total_markets", 0)


async def _precompute_economics():
    """Build the economics response and cache it."""
    from app.tasks.base import get_task_session
    from app.tasks.redis_state import get_redis_client
    from app.routes.economics import get_economics

    async with get_task_session() as db:
        response = await get_economics(db)

    rc = get_redis_client()
    payload = json.dumps(response, default=str)
    rc.set(f"{CACHE_PREFIX}economics", payload, ex=CACHE_TTL)
    rc.set(f"{CACHE_PREFIX}economics:stale", payload, ex=STALE_CACHE_TTL)
    _record_rendered_market_ids(rc, "economics", response)
    logger.info("Cached economics category page (%d markets)", response.get("total_markets", 0))
    return response.get("total_markets", 0)


async def _precompute_weather():
    """Build all weather sub-endpoint responses and cache them."""
    from app.tasks.base import get_task_session
    from app.tasks.redis_state import get_redis_client
    from app.routes.weather import (
        get_featured,
        get_cities,
        get_rain,
        get_events,
        get_climate,
        get_wildcards,
        get_cross_source,
    )

    async with get_task_session() as db:
        featured = await get_featured(db)
        cities = await get_cities(db)
        rain = await get_rain(db)
        events = await get_events(db)
        climate = await get_climate(db)
        wildcards = await get_wildcards(db)
        cross_source = await get_cross_source(db)

    rc = get_redis_client()
    for key, data in [
        ("weather:featured", featured),
        ("weather:cities", cities),
        ("weather:rain", rain),
        ("weather:events", events),
        ("weather:climate", climate),
        ("weather:wildcards", wildcards),
        ("weather:cross-source", cross_source),
    ]:
        rc.set(f"{CACHE_PREFIX}{key}", json.dumps(data, default=str), ex=CACHE_TTL)
    _record_rendered_market_ids(
        rc, "weather", featured, cities, rain, events, climate, wildcards, cross_source
    )

    logger.info("Cached all 7 weather sub-endpoints")
    return 7


async def _precompute_golf():
    """Build the golf response and cache the category page + the feed base.

    In addition to the category-page cache, this publishes the user-independent
    golf listing *base* (Queue 278) so ``GET /api/feed`` reads it from Redis on
    process-cold rather than paying the ~8.9s inline ``get_golf`` rebuild
    (#1475/#1459). Keeping this on the worker means the web dyno never runs the
    heavy rebuild after a restart — Redis already holds a servable base.
    """
    import asyncio
    from datetime import datetime, timezone
    from app.tasks.base import get_task_session
    from app.tasks.redis_state import get_redis_client
    from app.routes.golf import (
        GOLF_CATEGORY_CACHE_KEY,
        get_golf,
        warm_golf_tournament_pages,
    )
    from app.utils.golf_base import build_envelope, publish_envelope_sync
    from app.utils.golf_card_snapshot import SNAPSHOT_TTL_S, stamp_card_payload

    async with get_task_session() as db:
        response = await get_golf(db)

    rc = get_redis_client()

    # Stamp each tournament with a receipt over its own published win numbers and
    # register that snapshot separately (UX-P271 / CERT-746).
    #
    # The card key below is overwritten in place every hour, but a browser can be
    # holding the PREVIOUS response for up to `max-age` + `stale-while-revalidate`
    # afterwards. Registering the snapshot under a content address keeps those
    # bytes resolvable across the overwrite, so the progression table can bind to
    # the card actually on screen instead of the one that just replaced it. Written
    # BEFORE the card key so no client can ever read a receipt whose snapshot has
    # not been registered yet.
    snapshots = stamp_card_payload(response)
    for key, body in snapshots:
        rc.set(key, body, ex=SNAPSHOT_TTL_S)

    # Written through the same named constant both readers use (UX-P270): the
    # card route and the progression win-column authority.
    rc.set(GOLF_CATEGORY_CACHE_KEY, json.dumps(response, default=str), ex=CACHE_TTL)

    # Publish the freshness-tagged feed base (fresh + last-good keys).
    envelope = build_envelope(
        datetime.now(timezone.utc), response.get("tournaments", [])
    )
    publish_envelope_sync(rc, envelope)
    logger.info(
        "Cached golf category page + published feed base (%d tournaments)",
        len(envelope["tournaments"]),
    )

    # Warm top tournament detail pages only after category/feed-base caches are
    # safely published, on an isolated session + timeout (#13436).
    if os.getenv("GOLF_TOURNAMENT_CACHE_WARM_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    ):
        async def _warm_details() -> None:
            async with get_task_session() as warm_db:
                await warm_golf_tournament_pages(
                    warm_db, golf_data=response, only_live=False, redis_client=rc
                )

        try:
            await asyncio.wait_for(_warm_details(), timeout=20.0)
        except Exception:
            logger.debug("Hourly golf tournament detail warm failed", exc_info=True)

    return "ok"


async def _precompute_golf_schedule():
    """Warm the `/playoffs/golf` schedule cache (LAT-P126).

    A SEPARATE section from ``_precompute_golf``, which serves a different
    endpoint (``/api/golf``). Hanging this off that function's success path would
    reintroduce exactly the coupling LAT-P001 removed from the Discover warm: a
    hiccup in the listing build would silently stop warming the schedule.

    Why a warm and not just the route's cache: the route caches on a MISS, so
    without this the first visitor after every TTL lapse still pays the full set
    of DataGolf round trips. That is the hole LAT-P115 recorded after LAT-P108
    made ``/futures/movers`` fast and warm for nobody, and ``/playoffs/golf`` is a
    low-traffic page — the page where "the second reader is fast" ships the least.
    No new beat entry: this rides the hourly ``precompute_category_pages``, whose
    grid section already warms the OTHER half of this same page (#901).
    """
    from app.routes.playoffs import (
        GOLF_SCHEDULE_CACHE_KEY,
        GOLF_SCHEDULE_STALE_TTL_S,
        GOLF_SCHEDULE_TTL_S,
        fetch_golf_schedule_raw,
    )
    from app.tasks.redis_state import get_redis_client

    raw = await fetch_golf_schedule_raw()
    tours = raw.get("tours") or []
    if not tours:
        # Never overwrite a good cache with an empty fetch, and never let the
        # zero-yield case read as a success (gotcha #53).
        logger.warning(
            "Golf schedule warm produced ZERO tours — cache left untouched"
        )
        return {"tours": 0, "written": False}

    rc = get_redis_client()
    payload = json.dumps(raw, default=str)
    rc.set(GOLF_SCHEDULE_CACHE_KEY, payload, ex=GOLF_SCHEDULE_TTL_S)
    rc.set(f"{GOLF_SCHEDULE_CACHE_KEY}:stale", payload, ex=GOLF_SCHEDULE_STALE_TTL_S)
    tournaments = sum(len(t.get("tournaments") or []) for t in tours)
    logger.info(
        "Warmed golf schedule cache (%d tours, %d tournaments)",
        len(tours), tournaments,
    )
    return {"tours": len(tours), "tournaments": tournaments, "written": True}


CHAMP_PROBS_PREWARM_DEADLINE_S = 15.0


async def _prewarm_championship_probabilities(
    deadline_s: float = CHAMP_PROBS_PREWARM_DEADLINE_S,
    *,
    rc: object | None = None,
) -> dict:
    """Keep the shared championship-odds slot warm before its 300 s TTL expires (#11931).

    Runs inside the every-2-minute Discover beat. When the Redis slot is still
    younger than ``PREWARM_REFRESH_AFTER_S`` (150 s), this is a single Redis GET
    with zero Postgres work. Otherwise it runs the exact query the feed uses and
    republishes under the same 300 s TTL, keeping ``events.champ_probs`` (<2 ms)
    off the user-facing request path.
    """
    import asyncio
    import time as _time

    from app.routes.feed import _query_championship_probabilities
    from app.tasks.base import get_task_session
    from app.utils import championship_probs_cache as champ_cache

    client = rc if rc is not None else champ_cache._client()
    if client is None:
        return {"outcome": "skipped"}

    if not champ_cache.needs_prewarm(rc=client):
        return {"outcome": "fresh"}

    started = _time.monotonic()
    async with get_task_session() as db:
        probs = await asyncio.wait_for(
            _query_championship_probabilities(db),
            timeout=deadline_s,
        )
    computed_at = _time.time()
    written = champ_cache.write(probs, computed_at, rc=client)
    elapsed_ms = round((_time.monotonic() - started) * 1000.0, 1)
    logger.info(
        "Warmed championship probs cache (%d teams, written=%s, %.1f ms)",
        len(probs),
        written,
        elapsed_ms,
    )
    return {
        "outcome": "ok" if written else "write_failed",
        "teams": len(probs),
        "elapsed_ms": elapsed_ms,
    }


async def _precompute_discover_candidate_base():
    """Every-2-minute Discover warm pass: candidate-ID base, then cold responses.

    Three independent units of work share this beat (LAT-P001 adds the second
    rather than a new beat entry, which the queue forbids; #11931 adds proactive
    championship-odds slot refresh):

    1. ``_publish_discover_candidate_base`` — the Queue 285 candidate-ID base.
    2. ``_prewarm_championship_probabilities`` — keeps ``bainluck:feed:champ_probs:v1``
       fresh before its 300 s TTL expires so web requests never pay the ~2.5 s scan.
    3. ``_prewarm_discover_feed_responses`` — the anonymous Discover + Sports
       first-paint response cache.

    They are deliberately decoupled: the base build has three early-return paths
    (kill switch, deadline, empty build), and if the pre-warm hung off the success
    path a base hiccup would silently stop warming the feed — reintroducing the
    exact 5–11s cold miss this was added to remove, with no signal. Each unit is
    independently guarded and reported.
    """
    base_result = None
    try:
        base_result = await _publish_discover_candidate_base()
    except Exception:
        logger.exception("Discover candidate base publish failed")
        base_result = "error"

    try:
        champ_result = await _prewarm_championship_probabilities()
    except Exception:
        logger.exception("Championship probabilities pre-warm failed")
        champ_result = "error"

    standing_roundups_result = None
    try:
        standing_roundups_result = await _prewarm_standing_roundups()
    except Exception:
        logger.exception("Standing round-ups pre-warm failed")
        standing_roundups_result = "error"

    sd_token = _LAST_SPORTS_DAY_PREWARM_RESULT.set(None)
    try:
        try:
            prewarm_result = await _prewarm_discover_feed_responses()
        except Exception:
            logger.exception("Discover feed response pre-warm failed")
            prewarm_result = "error"
        sports_day_result = _LAST_SPORTS_DAY_PREWARM_RESULT.get()
    finally:
        _LAST_SPORTS_DAY_PREWARM_RESULT.reset(sd_token)

    if isinstance(base_result, int) and not isinstance(base_result, bool) and base_result > 0:
        from app.utils.heartbeat import ping_heartbeat_async

        await ping_heartbeat_async("HEARTBEAT_URL_DISCOVER_BASE")

    terminal = "complete"
    terminal_reason: str | None = None
    if isinstance(sports_day_result, dict):
        sd_failed = int(sports_day_result.get("failed") or 0)
        sd_warmed = int(sports_day_result.get("warmed") or 0)
        if sports_day_result.get("terminal") == "failed" or sports_day_result.get("outcome") == "error" or (
            sd_failed > 0 and sd_warmed == 0
        ):
            terminal = "failed"
            terminal_reason = f"sports_day_zero_filled:failed={sd_failed}"
        elif sd_failed > 0 or sports_day_result.get("terminal") == "partial":
            terminal = "partial"
            terminal_reason = (
                f"sports_day_partial:warmed={sd_warmed},failed={sd_failed}"
            )
    if terminal == "complete" and prewarm_result == "error" and base_result == "error":
        terminal = "failed"
        terminal_reason = "discover_base_and_feed_prewarm_error"
    elif terminal == "complete" and "error" in (
        base_result,
        champ_result,
        standing_roundups_result,
        prewarm_result,
    ):
        terminal = "partial"
        terminal_reason = "substep_error"

    summary: dict[str, Any] = {
        "candidate_base": base_result,
        "champ_probs": champ_result,
        "standing_roundups": standing_roundups_result,
        "feed_prewarm": prewarm_result,
        "terminal": terminal,
    }
    if isinstance(sports_day_result, dict):
        summary["sports_day"] = sports_day_result
    if terminal_reason is not None:
        summary["terminal_reason"] = terminal_reason
    return summary


async def _publish_discover_candidate_base():
    """Precompute + publish the anonymous-default Discover candidate-ID base (Queue 285).

    Runs the exact ordered candidate-pool queries the feed uses
    (``feed._compute_ordered_candidate_ids`` — the same source both the request
    path and this task call) for the anonymous default key (``sport=None``,
    ``static_tag_filter=None``) and publishes the user-independent ordered ID list
    as a versioned, freshness-tagged envelope. ``GET /api/feed`` then reads this
    on a cold response-cache key instead of re-running the ~3–6s nine-query
    discovery, so page one and page two of the same anonymous scroll (and native's
    50/200 shapes) reuse one base.

    Contracts honoured:

    * **Kill switch** — when the Redis ``discover_candidate_base:enabled`` key is
      ``"0"`` the build is skipped entirely (the feed also ignores the base and
      runs direct queries).
    * **Failed/partial builds never replace last-good** — the envelope is
      published ONLY when the build produced a non-empty, valid ID list within the
      deadline. An empty/invalid/timed-out build leaves the prior last-good key
      untouched.
    * **Measured** — build wall time and per-pool DB row counts are logged.
    * **Bounded** — the build is deadline-guarded so it can never run long.

    Only the anonymous default key is beat-warmed; arbitrary sport/static-tag feed
    requests populate their own correctly-keyed base on first request (or fall
    back to direct queries), per ``candidate_base.get_candidate_base``.
    """
    import asyncio
    import os
    import time
    from datetime import datetime, timezone

    from app.tasks.base import get_task_session
    from app.tasks.redis_state import get_redis_client
    from app.routes.feed import _compute_ordered_candidate_ids
    from app.utils.candidate_base import (
        CANDIDATE_BASE_ENABLED_KEY,
        base_identity,
        build_envelope,
        payload_valid,
        publish_candidate_base_sync,
    )

    rc = get_redis_client()

    # Kill switch — skip the build (and DB load) entirely when disabled.
    try:
        raw_enabled = rc.get(CANDIDATE_BASE_ENABLED_KEY)
        if raw_enabled is not None:
            value = (
                raw_enabled.decode()
                if isinstance(raw_enabled, (bytes, bytearray))
                else raw_enabled
            )
            if str(value).strip() == "0":
                logger.info("Discover candidate base precompute skipped — kill switch off")
                return "disabled"
    except Exception:
        logger.debug("candidate base kill-switch read failed", exc_info=True)

    try:
        deadline_s = float(os.getenv("CANDIDATE_BASE_BUILD_DEADLINE_S", "20"))
    except (TypeError, ValueError):
        deadline_s = 20.0

    now = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    fun_admission_ids: list[int] = []
    try:
        async with get_task_session() as db:
            market_ids, pool_counts, curator_ids = await asyncio.wait_for(
                _compute_ordered_candidate_ids(
                    db,
                    now,
                    None,
                    None,
                    fun_admission_ids_out=fun_admission_ids,
                ),
                timeout=deadline_s,
            )
    except asyncio.TimeoutError:
        logger.warning(
            "Discover candidate base build exceeded %.0fs deadline — keeping last-good",
            deadline_s,
        )
        return "timeout"
    build_ms = round((time.perf_counter() - t0) * 1000, 1)

    identity = base_identity(None, None)
    envelope = build_envelope(
        now,
        identity,
        market_ids,
        pool_counts=pool_counts,
        external_curator_recall_ids=curator_ids,
        fun_admission_ids=fun_admission_ids if fun_admission_ids else None,
    )

    # Failed/partial builds never replace last-good: only publish a fully-built,
    # non-empty, valid envelope.
    if not market_ids or not payload_valid(envelope, expected_identity=identity):
        logger.warning(
            "Discover candidate base build empty/invalid (%d ids, %.1fms) — keeping last-good",
            len(market_ids),
            build_ms,
        )
        return "empty"

    publish_candidate_base_sync(rc, envelope)
    logger.info(
        "Published Discover candidate base (%d ids, pools=%s, build=%.1fms)",
        len(market_ids),
        pool_counts,
        build_ms,
    )
    return len(market_ids)


GRID_WARM_TIMEOUT_S = 120

#: ONE wall for the whole grids section (LAT-P131), the shape LAT-P100 already
#: gave the feed prewarm pass. Before this the section had a per-league ceiling
#: and no pass bound at all, so its worst case was `120 x len(GRID_WARM_LEAGUES)`
#: — 480 s against the task's own `soft_time_limit=300`. That was survivable only
#: because the list was four leagues long and none of them actually hit the
#: ceiling; it is not survivable at thirteen, and "lengthen the list and hope"
#: is exactly the move P128-2 refused to make without a budget.
#:
#: 180 s is sized from measurement, not taste. The hourly report for the run at
#: 2026-08-29T17:26:25Z shows the five non-grid sections costing **49.5 s**
#: (politics 17.3, entertainment 10.6, economics 11.3, weather 8.8, golf 1.5),
#: so 49.5 + 180 = **229.5 s worst case against a 300 s soft limit** — and the
#: typical pass is ~131 s of measured build, not 180. The margin is deliberate:
#: `time_limit=360` is a SIGKILL and gotcha "task_time_limit is HARD" says an
#: overrun is not a slow run, it is an untracked death.
GRID_WARM_PASS_BUDGET_S = 180.0

#: Every league with a grid config, ordered by MEASURED build cost, ascending.
#:
#: Measured 2026-08-29 on production against `/api/playoffs/{slug}?top=11` —
#: cache-INELIGIBLE (`cache_eligible = not debug and hours is None and top == 10`)
#: so it forces the rebuild, while `trend_hours = hours or config.trend_hours`
#: keeps the build byte-for-byte the one the warm beat asks for. An earlier pass
#: used `?hours=168`, which bypasses the cache too but OVERRIDES the league's own
#: trend window — a different build, and therefore not this number:
#:
#:   la-liga 0.41 · champions-league 0.62 · bundesliga 0.65 · epl 1.19 ·
#:   nhl 2.45 · mls 4.19 · ncaa-women-basketball 7.44 · wnba 7.66 · nba 8.54 ·
#:   nfl 8.6-25.3 (variable) · ncaa-football 14.76 · golf 15.94 · mlb 24.61
#:
#: 🔴 The ordering is an OPTIMISATION and the budget is the INVARIANT — do not
#: swap them round. `_prewarm_target_deadline` guarantees every league at least
#: `GRID_WARM_PASS_BUDGET_S / N` = 12.9 s at N=14 in EVERY order; ascending cost merely
#: buys the expensive tail the slack the cheap head did not spend (mlb, last,
#: is offered ~102 s against a measured 53.4 s on the beat). Costs rot, so the
#: per-league `duration_s` in the run report is the instrument for re-deriving
#: this order — not a re-read of this comment.
#:
#: ✅ `ncaa-basketball` JOINED THE LIST (LAT-P132, #2302) AND P131 WAS WRONG ABOUT
#: WHY IT WAS OUT. P131 recorded it as "the one league that cannot be built at
#: all" from a single 503 whose split read `app=17.87 s, db=7.26 s`. That split
#: also carried `unfinished=1`, and `app/utils/request_timing.py` documents what
#: that means: a statement STARTED and never recorded a finish, so its duration
#: is excluded from `db` and lands in `app` by subtraction. The 17.87 s "app" was
#: a query. 🔴 **`unfinished=1` makes a split PARTIAL — read it before reading
#: the `app`/`db` ratio, or the instrument will hand you the wrong owner.**
#: The league builds: two 200s on 2026-08-29 (20.8 s and 21.6 s, real payloads)
#: against the same 25 s wall it sometimes loses to. LAT-P132 took 16.2 s out of
#: its candidate scan (see `_external_id_prefix_condition` in `routes/playoffs.py`
#: — 24,465 ms -> 984 ms on the identical row set), which is what moves it from
#: "straddles the wall" to "warmable".
#:
#: ✅ ITS POSITION IS NOW MEASURED, AND THE MEASUREMENT MOVED IT (LAT-P331, #7124).
#: P132 placed `ncaa-basketball` last as an admitted PREDICTION (~6.4 s) and left
#: a standing instruction: "Re-derive from the run report's per-league
#: `duration_s` after deploy and move it — that is the instrument, not this
#: comment." The run at 2026-09-19T05:25:00Z is that instrument, on `92e360a1`:
#:
#:   epl 0.3 · la-liga 0.4 · bundesliga 1.5 · nhl 2.0 · mls 2.2 · wnba 2.8 ·
#:   nfl 2.9 · champions-league 3.2 · nba 4.0 · ncaa-women-basketball 4.5 ·
#:   ncaa-football 6.5 · **ncaa-basketball 8.6** · golf 18.2 · **mlb 37.5**
#:
#: The prediction was the right order of magnitude and the wrong SEAT: at 8.6 s
#: `ncaa-basketball` is the eleventh-cheapest league, and it was sitting behind
#: the most expensive one. Only that one seat moves here. A full re-sort on a
#: single pass would be over-fitting — `nfl` is recorded above as "8.6-25.3
#: (variable)" and one sample is not a distribution — and the ordering is an
#: optimisation, so it earns nothing by being precise about leagues that are all
#: comfortably inside their share.
#:
#: 🔴 **WHY THE SEAT WAS LOAD-BEARING: a cheap league queued behind an expensive
#: one HALVES the expensive one's deadline.** `_prewarm_target_deadline` divides
#: what is LEFT by what is LEFT TO DO, so `mlb` at index 12 of 14 was offered
#: `budget_left / 2` — 65.75 s on the numbers above — because the allocator
#: reserves an EQUAL share for everything behind it, and what was behind it
#: needed 8.6 s. ~57 s of the 180 s pass budget was reserved for a league that
#: could not spend it and was then thrown away (`grid_budget_left_s` 85.4),
#: while `mlb` was killed at the 66 s line. #7124 recorded exactly that: an
#: `mlb` warm that reached 89.4 s against a 66.1 s deadline and published
#: nothing, on an hour when the same build cost 37.5 s two hours later. Last,
#: `mlb` is offered `budget_left / 1` and takes the 120 s per-league ceiling —
#: the 89.4 s case fits with room, and the pass's worst case is unchanged
#: (57.1 s of tail + 120 s + 44.8 s of non-grid sections = 222 s against a
#: 300 s soft limit).
#:
#: 🔴 This is the failure mode the `_prewarm_target_deadline` note below calls
#: out in the general: *"a per-item deadline multiplied by an item count is a
#: budget that silently tightens every time someone adds an item, and it fails
#: at the moment of the addition rather than at the moment of the mistake."*
#: Appending `ncaa-basketball` in P132 cut `mlb`'s deadline from ~102 s to
#: ~66 s; it cost nothing until `mlb`'s cost crossed 66 s, three weeks later.
#: **So: nothing is appended AFTER `mlb`.** A new league goes in at its measured
#: seat, and `test_the_most_expensive_league_is_not_throttled_by_a_cheap_tail`
#: fails if one lands behind it.
GRID_WARM_LEAGUES = [
    "la-liga",
    "champions-league",
    "bundesliga",
    "epl",
    "nhl",
    "mls",
    "ncaa-women-basketball",
    "wnba",
    "nba",
    "nfl",
    "ncaa-football",
    "golf",
    "ncaa-basketball",
    "mlb",
]

# Where the run report lands for the read-only admin rail. One key, overwritten
# per run, TTL well past the hourly beat so a missed beat still has a report to
# read (Redis is allkeys-lru — a cold key is evicted regardless of TTL, and an
# absent report is itself the signal that the beat is not running).
#
# 🔴 This TTL is RETENTION — how long the evidence survives — and it is not a
# freshness threshold. It used to be read as one, which is LAT-P330 below: the
# generosity that makes the evidence outlast an outage is exactly what makes it
# useless as the test for whether an outage is happening.
PRECOMPUTE_STATUS_KEY = "bainluck:precompute:category_pages:last"
PRECOMPUTE_STATUS_TTL = 6 * 3600

#: The producer's own cadence: `crontab(minute=25)` in `tasks/__init__.py`, one
#: pass an hour. Named here because the rail's freshness verdict is derived from
#: it rather than chosen — `test_admin_state_rails` reads the real beat entry and
#: fails if the schedule and this constant ever drift apart.
PRECOMPUTE_PERIOD_S = 3600

#: 🔴 LAT-P330 (#7109): freshness is graded against the CADENCE, never against
#: the key's own retention.
#:
#: `/api/admin/category-precompute/last` used to answer
#: ``stale = age_s > PRECOMPUTE_STATUS_TTL`` — the TTL of the very key it had
#: just read. That comparison is close to unfalsifiable. The report is SETEX'd
#: for exactly ``PRECOMPUTE_STATUS_TTL``, so a report old enough to be called
#: stale has almost always been dropped by Redis already, and the endpoint
#: returns ``status: unknown`` from the ``missing`` branch instead of ever
#: reaching the verdict. The only ages at which the field could read true are
#: the pass's own duration — the report is stamped ``started_at`` but written at
#: the pass's END — and only then after SIX consecutive hourly misses.
#:
#: What that cost: on 2026-09-19 the rail served ``status: ok``, ``stale: false``
#: over an ``age_seconds`` of 8124.4 while two consecutive passes had been
#: SIGKILLed at ``time_limit`` without writing a report. The one monitor that
#: could have seen a two-hour-dark beat reported healthy for the whole outage.
#:
#: Two periods and not one: a single missed pass is not a dead rail. The sibling
#: live-feed rail (`admin._warm_rail_status`) already grades this way, and its
#: own comment names reusing *this* rail's 6h TTL as the hazard to avoid — LAT-P182
#: fixed that copy and left this one. Two consecutive misses always read stale.
#:
#: The invariant that keeps the field answerable at all is
#: ``PRECOMPUTE_STATUS_STALE_AFTER_S < PRECOMPUTE_STATUS_TTL``: a threshold at or
#: past the retention is the original defect in a new costume, because the key
#: vanishes before the verdict can fire. A test asserts it directly.
PRECOMPUTE_STATUS_STALE_AFTER_S = 2 * PRECOMPUTE_PERIOD_S


# --- Discover/Sports cold-response pre-warm (LAT-P001) -----------------------
#
# Measured on production 2026-08-05 (see PROGRAM-LATENCY-REPORT.md): `/api/feed`
# is bimodal — a cache hit/stale_hit serves in 13–16ms, a genuine miss cost a
# p50 of 10,981ms. Nothing warmed the response cache except a user request that
# had already paid for the cold build, and at the observed ~8 feed requests/hour
# both the 60s fresh TTL and the 300s :stale mirror routinely lapsed between
# visitors. So the *first* visitor after a quiet period paid 5–11s.
#
# This warms the two cold first-paint shapes web actually issues. It is hosted
# inside the existing every-2-minute candidate-base beat rather than a new beat
# entry (the queue forbids a beat-schedule edit) — and 2min is comfortably inside
# the 300s stale window, so the mirror never decays and the worst case a visitor
# can see becomes a stale_hit, not a cold build.
#
# 🔴 **#2236 AMENDMENT — the sentence above is true of exactly the payloads it
# was written about, and false of the ones that matter most.** "2 min is
# comfortably inside the 300s stale window" stopped covering live-containing
# payloads the day #2216 gave them a 60s stale ceiling: their mirror is gone at
# 60s, a full minute before this beat's next tick can republish it. Measured on
# production v3911 as a clean repeating sawtooth — miss → hit → stale_hit →
# stale_hit → miss, every 60s, on `limit=50&mode=sports` and `limit=20&
# mode=sports` alike.
#
# The correction is NOT to loosen the ceiling and it is NOT to speed this pass
# up: this pass costs p50 9.8s / p95 14.2s (`measure_beat_cost.py`, 233 runs/24h,
# 2026-08-27) and running all of it three times as often to cover the shapes
# that happen to be live is paying for six warm targets to keep one warm. Live
# republication is its own, much narrower pass — `_prewarm_live_feed_shapes`
# below — firing at `FEED_LIVE_REPUBLISH_PERIOD_S` over ONLY the shapes this
# pass observed to be live, and skipping to near-zero cost when none are.
#
# The general clause, because this is the second time a period and a TTL have
# been set in different files: **a warm rail's period is part of the cache's
# freshness contract, not an implementation detail of the beat.** Whoever
# shortens a TTL is changing the period requirement of every warmer that feeds
# it, and will not know it. That is why `FEED_LIVE_REPUBLISH_PERIOD_S` is
# declared in `feed_cache.py` beside the ceiling instead of here beside the beat.
FEED_PREWARM_ENABLED_KEY = "discover_feed_prewarm:enabled"
# LAT-P099: 25.0 -> 20.0, because the worst case is a SUM and the fourth shape
# put it exactly on the task's soft limit — `test_prewarm_is_bounded` computes
# `20 (base) + DEADLINE * len(SHAPES)` and 20 + 25*4 = 120 == soft_time_limit.
#
# Lowering it costs nothing real, and the reason is not headroom arithmetic but
# what the deadline is FOR. It bounds the beat; it is not a licence for a slow
# build. The native client gives up at 6 s (`DiscoverViewModel.retryBudget`), so
# any shape still building at 20 s is warming a payload no user would have
# waited for — the request that shape serves has already failed. Against
# measurement it is not close: the WHOLE beat (base + every shape) runs at
# p50 9.8 s / p95 14.2 s on production (`measure_beat_cost.py`, 2026-08-27,
# 233 runs/24 h), and the shape this cycle adds measured 872 ms.
#
# The general form, because the next shape will hit this again: a per-item
# deadline multiplied by an item count is a budget that silently tightens every
# time someone adds an item, and it fails at the moment of the addition rather
# than at the moment of the mistake.
#
# LAT-P100 builds that general form. The pass now has ONE wall budget instead of
# a per-item deadline, so adding a target costs coverage inside a fixed bound
# rather than pushing the bound up until it hits `soft_time_limit`.
#
# 80.0 s is not a new number: it is EXACTLY the worst case the per-item form
# already permitted (`FEED_PREWARM_DEADLINE_S 20.0` x 4 shapes). The pass gains
# three targets at no increase in its own bound, which is the whole point of the
# change — the previous shape had to buy its room by cutting everyone's deadline.
FEED_PREWARM_PASS_BUDGET_S = 80.0


def _prewarm_target_deadline(
    remaining_budget_s: float, remaining_targets: int
) -> float:
    """Fair share of what is LEFT, over what is LEFT to do.

    🔴 **Gotcha #34, as an invariant rather than a caution.** A shared budget
    consumed in loop order starves whatever is last: give the pass 80 s and let
    each target take what it wants, and one slow first shape spends the lot while
    the shapes behind it get nothing — and the failure is invisible, because a
    starved warmer reports the same "the beat ran" as a healthy one.

    Dividing the REMAINING budget by the REMAINING targets fixes it with an
    arithmetic guarantee, not with care:

        deadline_i >= PASS_BUDGET / N   for EVERY i, in EVERY order.

    Proof (the test executes it; this is why it is true). Let B_i be the budget
    left before target i of N. B_0 = B. Target i is given B_i / (N - i) and
    cannot use more, so

        B_{i+1} >= B_i - B_i/(N-i) = B_i * (N-i-1)/(N-i).

    With B_i >= B * (N-i)/N by induction, B_{i+1} >= B * (N-i-1)/N — which is the
    hypothesis at i+1. Therefore every target's share B_i/(N-i) >= B/N.

    The upside is free and is the reason to divide the remainder rather than hand
    out fixed slices: a target that finishes early returns its unspent time to
    everyone behind it, so the common case (every shape warm in ~1 s) leaves the
    LAST target with almost the whole budget, while the pathological case still
    cannot push any target below its floor.
    """
    if remaining_targets <= 0:
        return 0.0
    return max(0.0, remaining_budget_s) / remaining_targets


def _prewarm_feed_target_deadline(
    remaining_budget_s: float, remaining_targets: int, floor_s: float
) -> float:
    """What is LEFT, minus a viable-build floor held back for each target behind.

    #10221 (Sentry BAINLUCK-144): the fair share above caps the FIRST target at
    ``PASS_BUDGET / N`` — 80 s / 7 = 11.4 s — however little the targets behind
    it need. Production killed ``discover`` at exactly 11.4 s on passes that
    finished the other six in ~10 s and left 55 s of the wall unspent. A killed
    build costs the same database work as one that publishes, so the cap was
    not protecting anyone; it was throwing the warm away.

    So the feed pass reserves ``floor_s`` (the cost of one build, the same floor
    the live republish uses to decide whether a start can pay) for every target
    still to come, and lets the current one spend the rest:

        deadline_i = max(B_i / (N - i), B_i - (N - i - 1) * floor_s)

    The guarantee is weaker than the fair share's on purpose, and is stated
    rather than implied: every target gets ``>= min(floor_s, B / N)``. Proof: a
    target taking the reservation branch leaves exactly ``floor_s`` for each one
    behind; a target taking the fair-share branch leaves the fair-share
    remainder, and the induction in `_prewarm_target_deadline` carries. With
    today's numbers discover's ceiling goes 11.4 s -> 44 s and the floor goes
    11.4 s -> 6 s; a healthy build of every shape (0.9-6.9 s) fits the floor.

    The grid warmer keeps `_prewarm_target_deadline`. Its leagues have no
    measured per-build floor, and an allocator is right for a population, not
    for every caller of the helper it replaces.
    """
    if remaining_targets <= 0:
        return 0.0
    budget = max(0.0, remaining_budget_s)
    return max(
        budget / remaining_targets,
        budget - (remaining_targets - 1) * max(0.0, floor_s),
    )


FEED_PREWARM_STATUS_KEY = "bainluck:precompute:feed_prewarm:last"
FEED_PREWARM_STATUS_TTL = 6 * 3600

# --- #2236: the live republish pass ------------------------------------------
#: Its own kill switch, separate from `FEED_PREWARM_ENABLED_KEY` on purpose. The
#: two passes have different costs and different blast radii: turning the main
#: warm off makes every first paint cold, turning this one off restores exactly
#: the pre-#2236 behaviour (a 60s sawtooth) and nothing worse. An operator who
#: needs to shed the republish beat must not have to take the 120s one down with it.
#: This pass ALSO honours the main switch — "the warm rail is off" must mean the
#: whole rail, or the switch is a lie.
FEED_LIVE_PREWARM_ENABLED_KEY = "discover_feed_live_prewarm:enabled"
FEED_LIVE_PREWARM_STATUS_KEY = "bainluck:precompute:feed_live_prewarm:last"

#: Redis hash: shape label -> "1" for every shape whose last warm produced a
#: payload containing a live card. Written by `_prewarm_feed_shape`, i.e. by the
#: SAME function for both passes, so the live set can never describe a warmer
#: other than the one that ran.
#:
#: A hash and not a per-key marker because the reader needs the whole set in one
#: round trip, and because a per-key marker would have to re-derive the response
#: cache key outside the route — the LAT-P001 two-writers-one-key trap, re-entered
#: for no gain. A label is what this pass actually selects on.
FEED_PREWARM_LIVE_SHAPES_KEY = "bainluck:precompute:feed_prewarm:live_shapes"

#: TTL on that hash, refreshed on every main pass. Deliberately > the 120s host
#: beat period and only just: if the main warm rail dies, this pass must stop
#: believing a stale liveness picture within a couple of its own periods rather
#: than republishing shapes that stopped being live an hour ago. It is a
#: dead-man's switch, not a cache.
FEED_PREWARM_LIVE_SHAPES_TTL_S = 300

#: Reserved field inside `FEED_PREWARM_LIVE_SHAPES_KEY` holding the epoch of the
#: last SUCCESSFUL warm, written on every warm whether or not the shape was live.
#:
#: WHY IT EXISTS (CERT-1914's BLOCK). Without it this key is not a dead-man's
#: switch, it is two facts nothing can tell apart. Redis has no empty hash: the
#: `hdel` below, applied to the LAST remaining live label, deletes the key. So a
#: healthy quiet night — every shape warmed, none of them live — leaves
#: `hgetall` returning `{}` and `TTL` returning `-2`, which is byte-for-byte the
#: reading produced by a rail that has not warmed in 300s. That is precisely the
#: one question the key exists to answer, and it was unanswerable. The heartbeat
#: is always written, so the hash is never empty, so the key's absence means what
#: the TTL comment above claims it means.
#:
#: A FIELD AND NOT A SECOND KEY, deliberately: the TTL that expires has to be the
#: same TTL the labels live under. Two keys can disagree about whether the switch
#: has fired, and the disagreement would be invisible for exactly one dead-man's
#: period — the window in which someone is reading this to decide whether the
#: rail is dead.
#:
#: Excluded from the live labels by name in `_live_prewarm_labels`; a shape label
#: can never collide with it (guard: `test_feed_live_prewarm.py`).
FEED_PREWARM_LIVE_HEARTBEAT_FIELD = "__host_warm_at"


def _record_shape_liveness(rc, label: str, live: bool) -> None:
    """Record (or clear) one shape's liveness in the shared live set. Never raises.

    Clearing matters as much as setting. A shape that goes not-live must LEAVE
    the set, or the republish pass keeps rebuilding a payload whose own TTL is 60/300
    and which the 120s pass already covers — paying three times over for nothing.
    The set is therefore always written, in both directions, on every warm.

    ALL THREE WRITES ARE ONE MULTI/EXEC, and the transaction is the dead-man's
    switch's whole guarantee (CERT-1920's BLOCK). As three separate round trips
    under the swallowing `except` below, a Redis or network interruption between
    them could land the heartbeat and lose the `expire` — leaving a hash with
    TTL -1, which never expires, which means the heartbeat this function writes
    to prove the rail is alive OUTLIVES THE RAIL. The admin surface would then
    report `present: true` on a rail that had been dead for a week, and being
    confidently wrong in that direction is worse than the ambiguity the heartbeat
    was added to remove. `pipeline(transaction=True)` makes the three commands a
    single buffered MULTI/EXEC: one round trip, applied by the server as a unit,
    so there is no interruption point at which a heartbeat can be published
    without the expiry that bounds it.

    THE HEARTBEAT IS STILL QUEUED FIRST, and the order is load-bearing rather
    than stylistic — inside the transaction as it was outside it. If the `hdel`
    ran first, clearing the last live label would delete the hash, and the
    `expire` behind it would then be a no-op against a missing key (CERT-1914).
    Queueing the heartbeat first means the hash always holds at least one field,
    so `hdel` can never empty it and the expiry always has a key to bind to.

    THE TTL IS REFRESHED UNCONDITIONALLY. It used to be refreshed only on the
    `live` branch, so a run of quiet warms let a 300s dead-man's switch expire
    underneath a rail that was succeeding every time — the same false "the rail
    is dead" reading by a second route.
    """
    # Imported here rather than read off a module-global: this module has no
    # module-level `time`, and a bare `_time` would raise `NameError` straight
    # into the `except` below — silently disabling the heartbeat while every test
    # that patches `rc` still passes. A guard asserts the write actually happens.
    import time as _clock

    try:
        # `transaction=True` is the load-bearing argument, not a default worth
        # leaving implicit: with `transaction=False` redis-py pipelines the same
        # three commands for one round trip but WITHOUT MULTI/EXEC, so a partial
        # apply is back on the table and the immortal heartbeat with it. A guard
        # asserts this exact keyword.
        pipe = rc.pipeline(transaction=True)
        pipe.hset(
            FEED_PREWARM_LIVE_SHAPES_KEY,
            FEED_PREWARM_LIVE_HEARTBEAT_FIELD,
            str(int(_clock.time())),
        )
        if live:
            pipe.hset(FEED_PREWARM_LIVE_SHAPES_KEY, label, "1")
        else:
            pipe.hdel(FEED_PREWARM_LIVE_SHAPES_KEY, label)
        pipe.expire(FEED_PREWARM_LIVE_SHAPES_KEY, FEED_PREWARM_LIVE_SHAPES_TTL_S)
        pipe.execute()
    except Exception:
        logger.debug("live-shape marker write failed for %s", label, exc_info=True)


def _live_prewarm_labels(rc) -> set[str]:
    """Labels the last warm observed to be live. Empty on any failure.

    Empty means "republish nothing", which is the correct direction: the cost of
    being wrong here is one 60s sawtooth (the pre-#2236 status quo), where the
    cost of failing the other way is the republish beat rebuilding every feed shape on
    the site off a Redis error.
    """
    try:
        raw = rc.hgetall(FEED_PREWARM_LIVE_SHAPES_KEY) or {}
    except Exception:
        logger.debug("live-shape marker read failed", exc_info=True)
        return set()
    labels = set()
    for key in raw:
        label = key.decode() if isinstance(key, (bytes, bytearray)) else str(key)
        # The dead-man's-switch heartbeat shares this hash and is NOT a shape.
        # Excluded by name: it matches no entry in `FEED_PREWARM_SHAPES`, so it
        # could never become a build target, but it WOULD inflate `live_labels`
        # in the status report and, through the `exclude=` argument, mask a
        # genuinely absent shape that happened to share its name. Both are
        # reporting bugs in the surface this key exists to make honest.
        if label == FEED_PREWARM_LIVE_HEARTBEAT_FIELD:
            continue
        labels.add(label)
    return labels


#: Redis hash: shape label -> the response-cache key the ROUTE resolved for that
#: shape on its last successful warm (LAT-P112).
#:
#: Written from the scope readback inside `_prewarm_feed_shape`, never derived
#: here. That distinction is the whole reason this is safe to add next to the
#: comment above `FEED_PREWARM_LIVE_SHAPES_KEY` forbidding a per-key marker: the
#: objection there is to RE-DERIVING the key outside the route, which is the
#: LAT-P001 two-writers trap. Recording the key the route itself produced is the
#: opposite move — it is the route's own answer, carried forward, and it cannot
#: drift from the key the request path reads because it IS that key.
FEED_PREWARM_SHAPE_KEYS_KEY = "bainluck:precompute:feed_prewarm:shape_keys"
FEED_PREWARM_PAGE_BASE_KEYS_KEY = "bainluck:precompute:feed_prewarm:page_base_keys"
FEED_PREWARM_MACHINERY_KEYS_KEY = "bainluck:precompute:feed_prewarm:machinery_keys"

#: TTL on that hash. NOT a dead-man's switch (unlike the liveness hash): a
#: remembered key going stale is harmless, because a shape's key changes only
#: when the shape itself changes and the next warm rewrites it. It is long
#: enough that the mapping outlives any hole this net exists to close — the
#: longest observed warm gap on production was 2,511s — and short enough that a
#: DELETED shape's mapping does not live in Redis forever.
FEED_PREWARM_SHAPE_KEYS_TTL_S = 86_400


def _record_shape_key_in_hash(rc, hash_key: str, label: str, cache_key: str) -> None:
    """Remember one route-resolved cache key inside a named Redis hash. Never raises."""
    try:
        rc.hset(hash_key, label, cache_key)
        rc.expire(hash_key, FEED_PREWARM_SHAPE_KEYS_TTL_S)
    except Exception:
        logger.debug("shape-key marker write failed for %s (%s)", label, hash_key, exc_info=True)


def _record_shape_cache_key(rc, label: str, cache_key: str) -> None:
    """Remember the route-resolved cache key for one shape. Never raises."""
    _record_shape_key_in_hash(rc, FEED_PREWARM_SHAPE_KEYS_KEY, label, cache_key)


def _decode_redis_key_hash(raw: Any) -> dict[str, str]:
    known: dict[str, str] = {}
    if not isinstance(raw, dict):
        return known
    for label_raw, key_raw in raw.items():
        label = (
            label_raw.decode() if isinstance(label_raw, (bytes, bytearray)) else str(label_raw)
        )
        key = key_raw.decode() if isinstance(key_raw, (bytes, bytearray)) else str(key_raw)
        known[label] = key
    return known


def _absent_prewarm_labels(rc, *, exclude: set[str] | None = None) -> set[str]:
    """First-paint shapes whose cached response is GONE — the LAT-P112 hole.

    WHY THIS EXISTS, in the numbers that produced it. `#2236`'s invariant
    (`PERIOD + BUDGET <= ceiling`) is stated against the host beat's DECLARED
    period of 120s. Measured on production 2026-08-29, the host beat
    `precompute-discover-candidate-base` does not deliver 120s: it is routed to
    the `background` queue, which sat at depth 25 while `realtime` sat at 0, and
    its last 49 fires had a p50 gap of 138s, TEN gaps over 300s, and a maximum
    of 2,511s. The non-live stale ceiling is 300s. So the anonymous Discover
    entry is not merely stale during those gaps — it is ABSENT, and the next
    person to open the app pays the full build. Production's own always-sampled
    window recorded that build at 3,722.7 ms against a 10.8 ms hit p50.

    The control that makes this a statement about the QUEUE and not about the
    scheduler: `prewarm-live-feed-shapes`, same beat scheduler, same 24 hours,
    routed to `realtime`, held a p50 gap of exactly its declared 40s with one
    excursion over 120s in 49 fires.

    So this net rides the rail that is actually punctual, and asks the only
    question the punctual rail is missing: is anything simply gone?

    Two properties it is built to have:

    * **It cannot invent work.** A label with no remembered key is SKIPPED, not
      built. That is the fail-closed direction: after a deploy the hash is empty
      and this net does nothing at all until the host rail warms each shape once
      and records its key — at which point the net arms itself, per shape,
      against the key that shape actually uses.
    * **It probes the mirror, not the head.** `<key>:stale` is what the request
      path falls back to (`routes/feed.py::_read_shared_feed_cache`). A missing
      HEAD with a live mirror is the ordinary between-warms state and costs a
      reader ~14ms; a missing MIRROR is the hole. Probing the head would make
      this pass rebuild every shape every 60s, which is the cost #2236's docstring
      explicitly refused to pay.

    Empty on any failure, for the same reason `_live_prewarm_labels` is.
    """
    exclude = exclude or set()
    candidates = [s["label"] for s in FEED_PREWARM_SHAPES if s["label"] not in exclude]
    if not candidates:
        return set()
    try:
        raw = rc.hgetall(FEED_PREWARM_SHAPE_KEYS_KEY) or {}
    except Exception:
        logger.debug("shape-key marker read failed", exc_info=True)
        return set()

    # Decode only. The emptiness check belongs at the USE site below and is
    # deliberately not duplicated here: two guards over one case mean neither
    # can be shown to be doing the work, because mutating either leaves the
    # other holding the line. LAT-P112's mutation battery found exactly that
    # and this is the collapse it forced.
    known = _decode_redis_key_hash(raw)

    # #12529: Discover web/app readers skip `feed_cache:*` and read
    # ONLY `feed:pagebase:*:stale` or `feed:machinery_pagebase:*:stale`. Check
    # those armed hashes too (failing closed when empty so unit-test mocks are
    # unaffected), still probing `:stale` mirrors only.
    try:
        known_pb = _decode_redis_key_hash(rc.hgetall(FEED_PREWARM_PAGE_BASE_KEYS_KEY) or {})
    except Exception:
        known_pb = {}

    known_mach: dict[str, str] = {}
    try:
        from app.routes.containers import containers_read_enabled
        from app.utils.container_machinery import container_machinery_enabled

        if container_machinery_enabled() and containers_read_enabled():
            known_mach = _decode_redis_key_hash(
                rc.hgetall(FEED_PREWARM_MACHINERY_KEYS_KEY) or {}
            )
    except Exception:
        known_mach = {}

    probe_keys: list[str] = []
    label_cache_keys: list[tuple[str, str, list[str]]] = []
    for label in candidates:
        cache_key = known.get(label)
        if not cache_key:
            # Unknown OR blank. Both mean "this shape has no key I can probe",
            # and both fail closed: a blank probed as a key would be
            # `EXISTS ":stale"` — 0 for every shape — which marks the whole pool
            # absent off one bad hash write.
            continue
        stale_key = f"{cache_key}:stale"
        probe_keys.append(stale_key)
        extra_stale_keys: list[str] = []
        # #12529: Discover web/app readers skip `feed_cache:*` and
        # read `feed:pagebase:*:stale` or `feed:machinery_pagebase:*:stale`.
        for extra_key in (known_pb.get(label), known_mach.get(label)):
            if not extra_key or extra_key == cache_key:
                continue
            extra_stale = f"{extra_key}:stale"
            probe_keys.append(extra_stale)
            extra_stale_keys.append(extra_stale)
        label_cache_keys.append((label, stale_key, extra_stale_keys))

    exists_map = _redis_exists_batch(rc, probe_keys)
    absent: set[str] = set()
    for label, stale_key, extra_stale_keys in label_cache_keys:
        stale_hit = exists_map.get(stale_key)
        if stale_hit is None:
            continue
        if not stale_hit:
            absent.add(label)
            continue
        for extra_stale in extra_stale_keys:
            extra_hit = exists_map.get(extra_stale)
            if extra_hit is None:
                break
            if not extra_hit:
                absent.add(label)
                break
    return absent

# The exact anonymous first-paint requests the clients issue:
#   Discover  frontend/app/discover/page.tsx -> initialFeedRequest() + event_pct 0.15
#   Sports    frontend/app/sports/page.tsx   -> initialFeedRequest() + mode "sports"
#   Native    DiscoverViewModel.firstPageLimit = 50, eventPct 0.15
#   Native    FeedViewModel.fetchSportsFeed -> fetchFeed(mode: "sports") at
#             APIClient.fetchFeed's DEFAULT limit of 50 (LAT-P099)
# The two web shapes are anonymous by the L2-242 shared-anon contract (no
# x-session-id on the cold first request), which is what makes ONE warmed key
# serve every first-time visitor. `test_feed_prewarm.py` pins each shape against
# its own client's constant.
#
# LAT-P089: the NATIVE shape is a different limit, so it is a different key, and
# nothing warmed it — measured cold on production 2026-08-25 at 6.5s
# server-side, alone over the client's whole 6s budget. Q407 rejected enrolling
# it, correctly, as a fix ON ITS OWN: the native client always sends
# x-session-id, so it is never the `anon` principal this warmer can reach. It is
# the other half of one fix. The inert-principal share in `routes/feed.py`
# routes such a request to the anonymous key; this entry is what makes that key
# warm when it gets there. Neither half is worth much without the other.
# LAT-P099: the SPORTS half of LAT-P089's fix was never applied, and the tab
# paid for it every single open. Measured on production 2026-08-27 (v3908,
# `06fdad74`), one fresh `x-session-id` per sample, the client's exact
# first-paint shape:
#
#     Discover native  limit=50 event_pct=0.15   57 ms   shared_hit  3/3
#     Sports   native  limit=50 mode=sports     872 ms   MISS        3/3
#     Sports   web     limit=20 mode=sports      18 ms   hit         3/3
#
# Same client, same release, same second — and the only difference between the
# 57 ms row and the 872 ms row is that one of them has a line in this tuple.
# Native asks `mode=sports` at APIClient.fetchFeed's DEFAULT limit of 50
# (`FeedViewModel.swift:499` -> `APIClient.swift:606`); the warmed sports shape
# is the WEB's limit of 20. A different limit is a different cache key, so the
# inert-principal share (`routes/feed.py:2224`) looked up an anonymous entry
# that nothing had ever published and fell through to a full cold build —
# 3 of 3 samples, `X-Feed-Cache: miss`, on the request that gates the tab's
# first paint.
#
# This is LAT-P089's own lesson arriving a second time, which is the part worth
# recording: that cycle explained at length that the native shape is a
# different key and enrolled `discover_native` — for the tab it was looking at.
# The sibling tab, one line below, was reasoned about in the same comment
# ("the anonymous Discover + Sports first-paint response cache") and left
# warming the wrong key. A fix scoped to the surface that surfaced the bug is
# how a class survives its own repair.
# LAT-P100: every shape now declares `include_events` and `include_futures`
# EXPLICITLY, because `_prewarm_feed_shape` used to hardcode both to True and
# both are part of the cache key (`feed_cache.feed_response_cache_key`). That
# hardcoding did not merely omit a shape — it made an entire class of shape
# UNWARMABLE, silently, and the Sports tab's events backfill was in that class
# from the day the warmer was written. A default here would rebuild the same
# trap one indirection deeper, so `test_feed_prewarm.py` asserts the declaration
# rather than trusting a default.
FEED_PREWARM_SHAPES: tuple[dict, ...] = (
    # #12529: Both Discover shapes sit FIRST so Wave 1 of `_prewarm_live_feed_shapes`
    # (`CONCURRENCY=3`) always starts them ahead of Sports shapes instead of starving
    # Wave 2 behind 3 Sports builds whenever live games span both tabs. `sports_native`
    # and `sports_native_events` remain in Wave 2.
    {
        "label": "discover",
        "limit": 20,
        "offset": 0,
        "event_pct": 0.15,
        "mode": None,
        "include_events": True,
        "include_futures": True,
    },
    {
        "label": "discover_native",
        "limit": 50,
        "offset": 0,
        "event_pct": 0.15,
        "mode": None,
        "include_events": True,
        "include_futures": True,
    },
    {
        "label": "sports",
        "limit": 20,
        "offset": 0,
        "event_pct": None,
        "mode": "sports",
        "include_events": True,
        "include_futures": True,
    },
    {
        "label": "sports_native",
        "limit": 50,
        "offset": 0,
        "event_pct": None,
        "mode": "sports",
        "include_events": True,
        "include_futures": True,
    },
    # LAT-P100: the native Sports tab's events-only backfill — the second of its
    # three requests, and the one that fills Live Now / Upcoming after the board
    # paints. `FeedViewModel.supplementalEventLimit = 200` via
    # `APIClient.fetchSportsEventBackfill` -> `fetchFeed(limit:, includeFutures:
    # false)`, which sends NO mode and NO event_pct. The Discover-default guard
    # at `routes/feed.py:1822` requires `include_futures` to be true, so it skips
    # this request and both stay None — and `{mode or 'discover'}` in the key
    # builder is what makes the warmer's None land on the route's None.
    #
    # Measured cold on production 2026-08-27 (slug 7833da68, fresh session per
    # sample): 151.5 ms p50, `X-Feed-Cache: miss` 8 of 8, max 721 ms.
    {
        "label": "sports_native_events",
        "limit": 200,
        "offset": 0,
        "event_pct": None,
        "mode": None,
        "include_events": True,
        "include_futures": False,
    },
)

def _publish_derived_siblings_from_parent(
    rc: Any,
    *,
    parent_label: str,
    parent_payload: Any,
    request_scope: Any,
    duration_s: float,
    artifact_age_s: float | None,
    killed_slugs: frozenset[str] | None = None,
) -> None:
    """Derive and publish ``limit=20`` sibling shapes from a freshly built ``limit=50`` parent (#13445 Option 2)."""
    spec = _PREWARM_DERIVED_SIBLINGS_VAR.get()
    if spec is None or not isinstance(parent_payload, dict) or not isinstance(request_scope, dict):
        return
    child_shapes, derived_out = spec
    if not child_shapes:
        return

    from app.routes.feed import FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY
    from app.utils.feed_cache import (
        build_feed_cache_metadata,
        dumps_feed_cache,
        encode_base_last_good,
        feed_page_base_cache_key,
        feed_page_base_last_good_key,
        feed_response_cache_key,
        feed_response_cache_ttls,
        live_stale_ceiling_seconds,
        payload_contains_live_event,
        render_feed_page_from_base,
    )
    from app.utils.feed_served_markets import market_ids_in_feed_payload, record_served_market_ids

    parent_mach = request_scope.get(FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY)
    if not isinstance(parent_mach, dict):
        return
    parent_cache_shape = parent_mach.get("cache_shape")
    parent_pb_body = parent_mach.get("page_base_body")
    if not isinstance(parent_cache_shape, dict) or not isinstance(parent_pb_body, dict):
        return

    pending_mach = _PREWARM_PENDING_MACH_BASES_VAR.get()
    parent_fresh_ttl = max(int(parent_mach.get("page_base_fresh_ttl") or 0), 1)
    parent_stale_ttl = max(int(parent_mach.get("page_base_stale_ttl") or 0), 1)
    parent_lg_body = parent_mach.get("page_base_last_good_body")
    child_lg_ttl = max(int(parent_mach.get("page_base_last_good_ttl") or 0), 1)
    age_s_val = float(artifact_age_s or 0.0)

    for child_shape in child_shapes:
        child_label = str(child_shape.get("label") or "")
        if not child_label:
            continue
        try:
            child_limit = int(child_shape["limit"])
            child_offset = int(child_shape.get("offset") or 0)
            child_payload = render_feed_page_from_base(
                parent_pb_body,
                limit=child_limit,
                offset=child_offset,
                guest_sports=child_shape.get("mode") == "sports",
            )
            if not isinstance(child_payload, dict):
                continue

            child_cache_shape = dict(parent_cache_shape)
            child_cache_shape["limit"] = child_limit
            child_cache_shape["offset"] = child_offset
            if "event_pct" in child_shape and child_shape["event_pct"] is not None:
                child_cache_shape["event_pct"] = child_shape["event_pct"]
            if "mode" in child_shape:
                child_cache_shape["mode"] = child_shape["mode"]
            child_cache_shape["include_events"] = bool(child_shape.get("include_events", True))
            child_cache_shape["include_futures"] = bool(child_shape.get("include_futures", True))

            child_live = payload_contains_live_event(child_payload)
            ceiling_s = live_stale_ceiling_seconds(child_payload)
            child_ttl, child_stale_ttl = feed_response_cache_ttls(
                my_teams_only=False,
                identified=False,
                live=child_live,
                oldest_artifact_age_s=age_s_val,
                strict_artifact_age_s=age_s_val,
                live_stale_ceiling_s=ceiling_s,
            )
            if child_live and (child_ttl <= 0 or child_stale_ttl <= 0):
                logger.warning(
                    "Feed pre-warm skipping derived %s from %s — expired live artifact headroom (ttl=%s stale_ttl=%s)",
                    child_label,
                    parent_label,
                    child_ttl,
                    child_stale_ttl,
                )
                continue

            child_payload["cache"] = build_feed_cache_metadata(
                "miss",
                ttl_seconds=child_ttl,
                stale_ttl_seconds=child_stale_ttl,
                live=child_live,
                built_at=parent_mach.get("age_origin"),
            )
            if "cache_version" in parent_payload:
                child_payload["cache_version"] = parent_payload["cache_version"]

            child_cache_key = feed_response_cache_key(
                user_id=None,
                session_id=None,
                **child_cache_shape,
            )
            pb_params = {
                k: v
                for k, v in child_cache_shape.items()
                if k not in ("offset", "edition", "machinery")
            }
            child_pb_key = feed_page_base_cache_key(**pb_params)
            child_pb_lg_key = feed_page_base_last_good_key(child_pb_key)

            child_pb_body = dict(parent_pb_body)
            if "limit" in child_pb_body:
                child_pb_body["limit"] = child_limit

            rc.setex(
                child_cache_key,
                max(int(child_stale_ttl), 1),
                dumps_feed_cache(child_payload),
            )
            rc.setex(
                child_pb_key,
                max(parent_stale_ttl, parent_fresh_ttl, 1),
                dumps_feed_cache(child_pb_body),
            )
            if isinstance(parent_lg_body, dict):
                child_lg_body = dict(parent_lg_body)
                if "limit" in child_lg_body:
                    child_lg_body["limit"] = child_limit
                encoded_lg = encode_base_last_good(dumps_feed_cache(child_lg_body))
                if encoded_lg is not None:
                    rc.setex(child_pb_lg_key, child_lg_ttl, encoded_lg)

            child_mach_base = dict(parent_mach)
            child_mach_base["cache_shape"] = child_cache_shape
            child_mach_base["page_base_key"] = child_pb_key
            child_mach_base["limit"] = child_limit
            child_mach_base["offset"] = child_offset
            mach_live_flag = False
            from app.utils.roundup_containers import roundup_feed_enabled

            if roundup_feed_enabled(
                mode=child_cache_shape.get("mode"),
                include_events=bool(child_cache_shape.get("include_events", True)),
                include_futures=bool(child_cache_shape.get("include_futures", True)),
            ):
                _child_pub_kwargs: dict[str, Any] = {}
                if killed_slugs is not None:
                    _child_pub_kwargs["killed_slugs"] = killed_slugs
                mach_res = _publish_machinery_feed_from_prewarm_base(
                    rc,
                    mach_base=child_mach_base,
                    label=child_label,
                    **_child_pub_kwargs,
                )
                if isinstance(mach_res, dict) and mach_res.get("outcome") == "ok":
                    if mach_res.get("page_base_key"):
                        _record_shape_key_in_hash(
                            rc,
                            FEED_PREWARM_MACHINERY_KEYS_KEY,
                            child_label,
                            str(mach_res["page_base_key"]),
                        )
                    mach_live_flag = bool(mach_res.get("live"))
                if pending_mach is not None:
                    pending_mach[child_label] = {
                        "mach_base": child_mach_base,
                        "killed_slugs": killed_slugs,
                        "force_retry": bool(
                            isinstance(mach_res, dict) and mach_res.get("incomplete")
                        ),
                    }

            child_enroll_live = bool(
                child_live or payload_contains_live_event(parent_pb_body) or mach_live_flag
            )
            _record_shape_liveness(rc, child_label, child_enroll_live)
            _record_shape_cache_key(rc, child_label, child_cache_key)
            _record_shape_key_in_hash(rc, FEED_PREWARM_PAGE_BASE_KEYS_KEY, child_label, child_pb_key)
            record_served_market_ids(rc, child_label, market_ids_in_feed_payload(child_payload))

            child_items = child_payload.get("items") or []
            derived_res = {
                "outcome": "ok",
                "derived_from": parent_label,
                "duration_s": round(duration_s, 3),
                "items": len(child_items),
                "live": child_live,
                "artifact_age_s": artifact_age_s,
            }
            if isinstance(child_payload.get("opening"), dict):
                derived_res["opening"] = dict(child_payload["opening"])
            derived_out[child_label] = derived_res
        except Exception as exc:
            logger.warning(
                "Feed pre-warm failed deriving %s from %s; "
                "parent already published and fallback will build directly: %s",
                child_label,
                parent_label,
                exc,
            )


def _group_live_prewarm_targets(
    targets: list[tuple[str, dict[str, Any]]],
    *,
    live_labels: set[str] | frozenset[str] = frozenset(),
    absent_labels: set[str] | frozenset[str] = frozenset(),
) -> tuple[list[tuple[str, dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Group ``limit=20`` sibling shapes under their same-tier ``limit=50`` parent (#13445 Option 2)."""
    grouped: list[tuple[str, dict[str, Any]]] = []
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for lbl, s in targets:
        parent_lbl = FEED_PREWARM_DERIVED_SIBLINGS.get(lbl)
        if parent_lbl:
            in_same_tier = (lbl in live_labels and parent_lbl in live_labels) or (
                lbl in absent_labels and parent_lbl in absent_labels
            ) or (not live_labels and not absent_labels and any(p == parent_lbl for p, _ in targets))
            if in_same_tier and any(p == parent_lbl for p, _ in targets):
                children_by_parent.setdefault(parent_lbl, []).append(s)
                continue
        grouped.append((lbl, s))
    return grouped, children_by_parent


#: Shapes whose ``offset=0, limit=20`` cached responses and ``page_base`` are
#: pure slices of a larger parent shape in the same priority tier (#13445 Option 2).
FEED_PREWARM_DERIVED_SIBLINGS: dict[str, str] = {
    "discover": "discover_native",
    "sports": "sports_native",
}

#: The two real shapes of `GET /api/futures/grouped-feed` — the Sports tab's
#: THIRD request, on both surfaces. Enrolled by LAT-P100 together with that
#: route's first response cache; before it, the route had none at all and both
#: shapes were rebuilt from scratch on every open by every person.
#:
#: The native tab does NOT send `sports_only`; the web page does
#: (`app/sports/page.tsx:109`). That is a different key and therefore a different
#: entry — the same "one row below the line being edited" shape difference that
#: cost the Sports tab 872 ms for two days in LAT-P099, written down here rather
#: than rediscovered.
GROUPED_FEED_PREWARM_SHAPES: tuple[dict, ...] = (
    {
        "label": "grouped_web",
        "category": None,
        "sport": None,
        "sports_only": True,
        "limit": 20,
    },
    {
        "label": "grouped_native",
        "category": None,
        "sport": None,
        "sports_only": False,
        "limit": 20,
    },
)

#: The WEB first-paint shapes, i.e. the ones whose `limit` must track
#: `FEED_PAGE_LIMIT`. Named so the guard test asserts over a declared set rather
#: than over "all shapes", which silently stopped being the same thing the
#: moment the native shape was enrolled.
FEED_PREWARM_WEB_LABELS: frozenset[str] = frozenset({"discover", "sports"})

#: The NATIVE first-paint shapes, whose `limit` must track the iOS client's
#: constant instead. Declared as its own set for the reason the web set is:
#: LAT-P099 shipped because "the native shape is enrolled" was true of one tab
#: and false of the other, and a test that asserts over a NAMED set fails when a
#: member goes missing, where a test asserting over "all shapes" cannot.
FEED_PREWARM_NATIVE_LABELS: frozenset[str] = frozenset(
    {"discover_native", "sports_native"}
)


def _build_prewarm_request(scope_key: str):
    """A synthetic anonymous ASGI request carrying the internal pre-warm marker."""
    from starlette.requests import Request

    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/feed",
            "headers": [],
            "query_string": b"",
            scope_key: True,
        }
    )


#: #12041 (Ruling 23-A) — per-shape opening withholding tracker for the warm
#: rail: warns when a shape's held-back set changes, and logs an error once if
#: the same card(s) remain held back after 15 minutes (900s).
FEED_PREWARM_OPENING_ESCALATE_AFTER_S = 900.0
_PREWARM_OPENING_WITHHELD_STATE: dict[str, dict] = {}


def _prewarm_opening_clock() -> float:
    return datetime.now(timezone.utc).timestamp()


def _reset_prewarm_opening_withheld_for_tests() -> None:
    _PREWARM_OPENING_WITHHELD_STATE.clear()


def _record_prewarm_opening_outcome(
    label: str,
    scope_opening: dict | None,
    *,
    now_epoch: float | None = None,
) -> dict | None:
    """Track, log and escalate held-back opening cards per shape (#12041)."""
    if not isinstance(scope_opening, dict):
        return None
    epoch = _prewarm_opening_clock() if now_epoch is None else float(now_epoch)
    withheld = [str(x) for x in (scope_opening.get("withheld") or [])]
    refusal_class = scope_opening.get("class")
    detail = scope_opening.get("detail")
    prev = _PREWARM_OPENING_WITHHELD_STATE.get(label)

    if not withheld:
        if prev and prev.get("withheld"):
            logger.warning(
                "Feed pre-warm opening withholding cleared for %s (was=%s) (#12041)",
                label,
                prev["withheld"],
            )
            _PREWARM_OPENING_WITHHELD_STATE.pop(label, None)
        return {
            "withheld": [],
            "class": None,
            "detail": None,
            "since": None,
        }

    prev_withheld = tuple(prev.get("withheld") or ()) if prev else ()
    if prev is None or prev_withheld != tuple(withheld):
        since_iso = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
        _PREWARM_OPENING_WITHHELD_STATE[label] = {
            "withheld": list(withheld),
            "class": refusal_class,
            "detail": detail,
            "since_ts": epoch,
            "since": since_iso,
            "escalated": False,
        }
        logger.warning(
            "Feed pre-warm opening held back %d card(s) for %s: withheld=%s "
            "class=%s since=%s detail=%s (#12041)",
            len(withheld),
            label,
            withheld,
            refusal_class,
            since_iso,
            detail,
        )
    else:
        since_ts = float(prev.get("since_ts", epoch))
        since_iso = str(prev.get("since") or datetime.fromtimestamp(since_ts, tz=timezone.utc).isoformat())
        prev["class"] = refusal_class
        prev["detail"] = detail
        elapsed_s = max(0.0, epoch - since_ts)
        if elapsed_s >= FEED_PREWARM_OPENING_ESCALATE_AFTER_S and not prev.get("escalated"):
            prev["escalated"] = True
            logger.error(
                "Feed pre-warm opening offender(s) still held back after %.0fs "
                "(>= %ds) for %s: withheld=%s class=%s since=%s detail=%s (#12041)",
                elapsed_s,
                int(FEED_PREWARM_OPENING_ESCALATE_AFTER_S),
                label,
                withheld,
                refusal_class,
                since_iso,
                detail,
            )

    return {
        "withheld": list(withheld),
        "class": refusal_class,
        "detail": detail,
        "since": _PREWARM_OPENING_WITHHELD_STATE[label]["since"],
    }


async def _prewarm_feed_shape(
    shape: dict, rc, *, deadline_s: float = FEED_PREWARM_PASS_BUDGET_S
) -> dict:
    """Rebuild and publish ONE anonymous feed shape. Never raises.

    ``deadline_s`` is this target's slice of the pass budget, allocated by
    ``_prewarm_target_deadline``. The default is the WHOLE budget on purpose: it
    exists so a direct call in a test is not a ``TypeError``, and making it the
    full pass budget rather than a plausible per-shape number means nobody can
    mistake it for a second, quieter definition of a per-shape allowance.
    """
    import asyncio
    import time as _time

    from fastapi import Response

    from app.tasks.base import get_task_session
    from app.routes.feed import get_feed
    from app.utils.feed_cache import (
        FEED_LIVE_REPUBLISH_MIN_HEADROOM_S,
        FEED_PREWARM_KEY_SCOPE_KEY,
        FEED_PREWARM_OPENING_SCOPE_KEY,
        FEED_PREWARM_SCOPE_KEY,
        FEED_RESPONSE_STALE_TTL_LIVE_SECONDS,
        dumps_feed_cache,
        feed_payload_was_built_by_this_request,
        feed_response_cache_ttls,
        live_stale_ceiling_seconds,
        payload_contains_live_event,
    )
    from app.utils.feed_served_markets import (
        market_ids_in_feed_payload,
        record_served_market_ids,
    )

    label = shape["label"]
    started = _time.monotonic()
    request = _build_prewarm_request(FEED_PREWARM_SCOPE_KEY)
    session_kwargs: dict[str, Any] = {}
    try:
        import inspect as _inspect

        sig = _inspect.signature(get_task_session)
        if "statement_timeout_ms" in sig.parameters or any(
            p.kind == _inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            session_kwargs["statement_timeout_ms"] = max(1000, int(deadline_s * 1000))
    except (TypeError, ValueError):
        pass
    _shape_killed_slugs: frozenset[str] | None = None
    _shape_killed_member_sets: dict[str, frozenset[int]] = {}
    _is_machinery_shape = bool(
        shape.get("mode") is None
        and shape.get("include_events")
        and shape.get("include_futures")
    )
    try:
        async with get_task_session(**session_kwargs) as db:
            payload = await asyncio.wait_for(
                get_feed(
                    response=Response(),
                    request=request,
                    limit=shape["limit"],
                    offset=shape["offset"],
                    sport=None,
                    # The warmer only warms the anonymous Discover/sports first
                    # paints; the /categories/<slug> browse shapes are not warmed.
                    # This must still be passed EXPLICITLY — an omitted route
                    # parameter arrives as the `Query(...)` object itself, which
                    # is truthy and would stringify into the cache key.
                    category=None,
                    include_events=shape["include_events"],
                    include_futures=shape["include_futures"],
                    my_teams_only=False,
                    mode=shape["mode"],
                    tags=None,
                    event_pct=shape["event_pct"],
                    # T4-B2 / #5102. A warmer never pins: it exists to MINT the
                    # current edition, and a pinned build would republish an
                    # older order as the warm one. Passed explicitly for the
                    # reason stated above `category`.
                    edition=None,
                    debug=False,
                    debug_ground_truth=False,
                    debug_personalization=False,
                    exclude_reviewed=False,
                    reviewer=None,
                    reviewed_surface=None,
                    machinery=None,
                    secret=None,
                    db=db,
                    user=None,
                ),
                timeout=deadline_s,
            )
            if _is_machinery_shape:
                from app.utils.machinery_proposal_feedback import _query_killed_machinery_state

                killed_set, killed_members, killed_ok, _ = await _query_killed_machinery_state(db)
                if killed_ok:
                    _shape_killed_slugs = killed_set
                    _shape_killed_member_sets = killed_members
    except asyncio.TimeoutError:
        logger.error(
            "Feed pre-warm TIMEOUT for %s after %.1fs — the request path will "
            "rebuild cold (LAT-P001)",
            label,
            deadline_s,
        )
        return {"outcome": "timeout", "duration_s": round(_time.monotonic() - started, 1)}
    except Exception as exc:
        logger.exception("Feed pre-warm failed for %s", label)
        return {
            "outcome": "error",
            "duration_s": round(_time.monotonic() - started, 1),
            "error": str(exc)[:200],
        }

    duration_s = round(_time.monotonic() - started, 1)
    _opening_report = _record_prewarm_opening_outcome(
        label, request.scope.get(FEED_PREWARM_OPENING_SCOPE_KEY)
    )

    # A DEGRADED build must never become shared truth — same contract the request
    # path enforces (Queue 283 / C80). Leave the prior last-good in place.
    if not isinstance(payload, dict) or payload.get("build_quality", "complete") != "complete":
        logger.warning(
            "Feed pre-warm produced a degraded build for %s (%s) — keeping last-good",
            label,
            (payload or {}).get("degraded_reason") if isinstance(payload, dict) else "no_payload",
        )
        return {
            "outcome": "degraded",
            "duration_s": duration_s,
            "degraded_reason": (payload or {}).get("degraded_reason")
            if isinstance(payload, dict)
            else None,
        }

    items = payload.get("items") or []
    if not items:
        # LAT-P261 (#3904): SAY WHY. `outcome: empty` on its own is the reason
        # this took three queues to name. An empty page and a REFUSED page are
        # different events with different fixes, and the route already
        # distinguishes them — it stamps `cache.reason` (`input_age_ceiling` for
        # the CERT-1864 refusal) and a `cache.status` of `unavailable`. The rail
        # was throwing that away and reporting a single undifferentiated word,
        # so the only instrument pointed at this bug could not tell "the world
        # is empty" from "we built a good page and declined to serve it".
        #
        # Carried onto the report rather than only into the log because the log
        # buffer is ~3 minutes and the report is what
        # `/api/admin/feed-live-prewarm/last` serves — an instrument that has to
        # be caught in the act is not an instrument (gotcha #53: make the
        # zero-yield case loud).
        _cache_meta = payload.get("cache")
        _reason = (
            _cache_meta.get("reason") if isinstance(_cache_meta, dict) else None
        )
        _status = (
            _cache_meta.get("status") if isinstance(_cache_meta, dict) else None
        )
        if _reason == "opening_unsupported":
            logger.warning(
                "Feed pre-warm produced an EMPTY feed for %s (cache_status=%s "
                "reason=%s) — seated shape has no last-good fallback (#12041)",
                label,
                _status,
                _reason,
            )
        else:
            logger.warning(
                "Feed pre-warm produced an EMPTY feed for %s (cache_status=%s "
                "reason=%s) — keeping last-good",
                label,
                _status,
                _reason,
            )
        _empty_result = {
            "outcome": "empty",
            "duration_s": duration_s,
            "empty_reason": _reason,
            "cache_status": _status,
        }
        if _opening_report is not None:
            _empty_result["opening"] = _opening_report
        return _empty_result

    # #3941: THE THIRD REFUSAL, and it is the same refusal as the two above.
    #
    # Both gates above end in "keeping last-good": a pass that did not produce a
    # good page must not overwrite the page that is already there. This one
    # closes the case they were both written for and neither reached — a page
    # the route DID NOT BUILD.
    #
    # When the input-age ceiling trips (CERT-1864), branch (b) of the route
    # returns a still-valid PRIOR payload, and it is careful about it: the TTLs
    # it stamps are computed from that payload's own age, not this request's, so
    # a 55-second-old fallback gets the five seconds it has left. The rail then
    # threw that away. `feed_response_cache_ttls` below is called without
    # `oldest_artifact_age_s`, which defaults to `0.0` — and the page the route
    # had just refused as too old was republished under a full 30s/60s window,
    # by the one writer whose whole job is keeping this shape UNDER the ceiling.
    # It defeated both existing gates on its merits: `build_quality` is
    # "complete" (it WAS a complete build, merely an old one) and `items` is
    # non-empty (that is the entire point of serving a prior page).
    #
    # 🔴 REFUSE, RATHER THAN HONOUR THE PAYLOAD'S OWN SHORTER TTL. Honouring it
    # would also be sound arithmetic, and it was the other candidate. Refusing
    # wins on three counts: it cannot overwrite an entry FRESHER than the
    # fallback (the rail forces a rebuild, so it never read the live entry and
    # cannot know); it keeps the provenance, because a republished `last_good`
    # is served as a plain `hit` on the very next read and the refusal becomes
    # unrecoverable from outside the process; and it is the answer the function
    # already gives twice, so it adds no fourth policy to reason about.
    #
    # It is NOT #3841's fix and must not be mistaken for one. Nothing here
    # passes an artifact age into the TTLs of a page this pass built, so the
    # published window is byte-identical to today's on every healthy pass — the
    # `artifact_TTL + PERIOD + lateness <= CEILING` arithmetic that forces
    # `artifact_TTL <= 20` is never entered. This fires only when the route has
    # already declined to build, which the post-#3904 baseline measured at
    # 0 refusals in 164 samples.
    if not feed_payload_was_built_by_this_request(payload):
        _cache_meta = payload.get("cache")
        _status = (
            _cache_meta.get("status") if isinstance(_cache_meta, dict) else None
        )
        _reason = (
            _cache_meta.get("reason") if isinstance(_cache_meta, dict) else None
        )
        # LOUD, on the report and not only in the ~3-minute log buffer, for the
        # reason LAT-P261 (#3904) made this rail say WHY an empty pass was empty:
        # an instrument that has to be caught in the act is not an instrument
        # (gotcha #53). `/api/admin/feed-live-prewarm/last` serves this.
        logger.warning(
            "Feed pre-warm got a page it did not BUILD for %s (cache_status=%s "
            "reason=%s) — keeping last-good rather than republishing it under a "
            "fresh window (#3941)",
            label,
            _status,
            _reason,
        )
        return {
            "outcome": "not_built",
            "duration_s": duration_s,
            "cache_status": _status,
            "not_built_reason": _reason,
        }

    # Publish under the key the route itself resolved (scope readback), so the
    # warmed key cannot drift from the key the request path reads.
    cache_key = request.scope.get(FEED_PREWARM_KEY_SCOPE_KEY)
    if not cache_key:
        logger.error(
            "Feed pre-warm got no resolved cache key for %s — the route did not take "
            "the cacheable path; nothing published (LAT-P001)",
            label,
        )
        return {"outcome": "no_key", "duration_s": duration_s}

    # #2216: the warmer is the SECOND writer on these keys and it must apply the
    # live ceiling identically to the route. This matters more here than on the
    # request path, not less: the warmer REPUBLISHES on a beat, so a warmer left
    # on the 60s/300s principal TTLs would keep the anonymous Discover key alive
    # at up to 360s forever, and a live score inside it with it. Same failure
    # shape LAT-P001 closed on the key builder — two writers, one of them quietly
    # disagreeing — which is why both now go through one function.
    _slice_live = payload_contains_live_event(payload)
    ttl, stale_ttl = feed_response_cache_ttls(
        my_teams_only=False,
        identified=False,
        live=_slice_live,
        live_stale_ceiling_s=live_stale_ceiling_seconds(payload),
    )

    # --- #3841: MEASURE the age of the inputs, and do not spend it -----------
    #
    # #3841 asks for one number before it asks for a fix, and it is right to:
    # "how often does a warmer-published live entry actually carry a NON-ZERO
    # artifact age" decides whether this is a p2 or a footnote. Nothing recorded
    # it, so nobody could answer, and the issue has been re-argued for seven
    # consecutive queues on an unmeasured premise.
    #
    # 🔴 IT CANNOT BE MEASURED FROM OUTSIDE, WHICH IS WHY IT IS RECORDED HERE.
    # LAT-P268 tried: `cache.built_at` on a served response is the artifact
    # ORIGIN (`time.time() - oldest_consumed_artifact_age_s`, routes/feed.py,
    # CERT-1864), so `now - built_at` on a reader's response is the TOTAL content
    # age — artifact age and response-cache age already summed, with no term
    # recoverable from the other. 111 production samples over 310s on a live
    # evening bounded the sum (p50 41.3s, p95 57.7s, max 60.16s, 1 read past the
    # 60s live ceiling) and could not separate it. At the publish instant those
    # two terms have not yet been mixed: the response age is zero and `now -
    # built_at` IS the artifact age, alone. That instant happens exactly here.
    #
    # This is the shared-reuse sink's own reading, carried in the payload the
    # route just stamped — not a second age computation, which #3841's acceptance
    # explicitly rules out.
    #
    # 🔴 RECORDED, NEVER SPENT. It is deliberately NOT passed to
    # `feed_response_cache_ttls` above, and `test_the_rail_does_not_pass_an_
    # artifact_age_into_its_own_ttls` holds that line. Spending it shortens the
    # published window to `CEILING - age`, and the republish invariant needs the
    # whole of it: `PERIOD + BUDGET + MIN_HEADROOM == 30 + 20 + 10 == 60 ==
    # FEED_RESPONSE_STALE_TTL_LIVE_SECONDS`, an identity whose own comment says
    # "the reserve is spent". So today's constants leave EXACTLY ZERO room for a
    # non-zero artifact age, and any amount of it spent here comes out of the
    # seconds this beat is allowed to run late before a reader eats a cold build.
    # That is the trade #3827 and the external audit both refuse ("shortening TTL
    # in isolation can bring cold builds back"), and it is why the fourth term
    # needs the ceiling arithmetic re-derived rather than one keyword argument.
    # The number below is what that re-derivation has been missing.
    _artifact_age_s = None
    _cache_meta = payload.get("cache")
    if isinstance(_cache_meta, dict) and isinstance(
        _cache_meta.get("built_at"), (int, float)
    ):
        _artifact_age_s = round(
            max(0.0, _time.time() - float(_cache_meta["built_at"])), 3
        )

    # #12361: this is a second writer on the feed route's numeric cache keys.
    body = dumps_feed_cache(payload)
    rc.setex(cache_key, ttl, body)
    rc.setex(f"{cache_key}:stale", stale_ttl, body)
    # #12288: also publish the anonymous page base via sync Redis (Celery
    # ForkPoolWorker closes asyncio loops between tasks) and, when the
    # machinery switch is on for Discover shapes, splice the cached machinery
    # groupings onto the just-built base in pure Python (<5 ms, 0 DB queries)
    # so `machinery=1` readers hit warm Redis (~15 ms) with zero 5-minute misses.
    from app.utils.feed_cache import (
        FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY,
        encode_base_last_good,
        feed_page_base_last_good_key,
        strip_live_and_started_items_for_last_good,
    )

    _mach_base_ctx = request.scope.get(FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY)
    _pb_key_recorded: str | None = None
    _mach_pub_res: dict | None = None
    if isinstance(_mach_base_ctx, dict) and _mach_base_ctx.get("page_base_key"):
        try:
            _pb_key = str(_mach_base_ctx["page_base_key"])
            _pb_json = dumps_feed_cache(_mach_base_ctx["page_base_body"])
            _pb_lg_body = _mach_base_ctx.get(
                "page_base_last_good_body"
            ) or strip_live_and_started_items_for_last_good(
                _mach_base_ctx["page_base_body"],
                now=_time.time(),
            )
            _pb_lg_json = dumps_feed_cache(_pb_lg_body)
            _pb_fresh = int(_mach_base_ctx.get("page_base_fresh_ttl") or ttl)
            _pb_stale = int(_mach_base_ctx.get("page_base_stale_ttl") or stale_ttl)
            _pb_lg_ttl = int(_mach_base_ctx.get("page_base_last_good_ttl") or stale_ttl)
            _redis_setex_batch(
                rc,
                [
                    (_pb_key, _pb_fresh, _pb_json),
                    (f"{_pb_key}:stale", _pb_stale, _pb_json),
                    (
                        feed_page_base_last_good_key(_pb_key),
                        _pb_lg_ttl,
                        encode_base_last_good(_pb_lg_json),
                    ),
                ],
            )
            _pb_key_recorded = _pb_key
        except Exception:
            logger.debug("Sync page-base publish failed for %s", label, exc_info=True)
        if (
            shape.get("mode") is None
            and shape.get("include_events")
            and shape.get("include_futures")
        ):
            try:
                _pub_kwargs: dict[str, Any] = {}
                if _shape_killed_slugs is not None:
                    from app.utils.machinery_proposal_feedback import (
                        store_killed_machinery_grouping_slugs_sync,
                        store_killed_machinery_state_sync,
                    )

                    store_killed_machinery_grouping_slugs_sync(rc, _shape_killed_slugs)
                    store_killed_machinery_state_sync(
                        rc, _shape_killed_slugs, _shape_killed_member_sets
                    )
                    _pub_kwargs["killed_slugs"] = _shape_killed_slugs
                    _pub_kwargs["killed_member_sets"] = _shape_killed_member_sets
                _mach_pub_res = _publish_machinery_feed_from_prewarm_base(
                    rc,
                    mach_base=_mach_base_ctx,
                    label=label,
                    **_pub_kwargs,
                )
            except Exception:
                logger.warning(
                    "Machinery feed pre-warm splice failed for %s",
                    label,
                    exc_info=True,
                )
                _mach_pub_res = {"outcome": "error"}
            _needs_post_gather_resplice = (
                not isinstance(_mach_pub_res, dict)
                or _mach_pub_res.get("outcome") != "ok"
                or bool(_mach_pub_res.get("live"))
            )
            if _needs_post_gather_resplice:
                _pending_sink = _PREWARM_PENDING_MACH_BASES_VAR.get()
                if _pending_sink is not None:
                    _pending_sink[label] = {
                        "mach_base": _mach_base_ctx,
                        "killed_slugs": _shape_killed_slugs,
                        "killed_member_sets": _shape_killed_member_sets,
                        "force_retry": (
                            not isinstance(_mach_pub_res, dict)
                            or _mach_pub_res.get("outcome") != "ok"
                        ),
                    }
    # #2236 + #12529: A shape's page base / spliced `:machinery` deck can hold
    # live events at seats >= 20 even when its 20-card slice has `live=False`.
    # Enroll any shape whose slice, page base, OR spliced machinery deck is live
    # so web Discover (`limit=20`) never falls off the 30s live rail during games.
    _base_live = bool(
        isinstance(_mach_base_ctx, dict)
        and payload_contains_live_event(_mach_base_ctx.get("page_base_body"))
    )
    _mach_live = bool(
        isinstance(_mach_pub_res, dict)
        and _mach_pub_res.get("outcome") == "ok"
        and _mach_pub_res.get("live")
    )
    live = bool(_slice_live or _base_live or _mach_live)
    _record_shape_liveness(rc, label, live)
    # LAT-P112: carry the key the route just resolved forward, so the punctual
    # republish pass can ask whether this shape's entry has GONE without re-deriving
    # a key of its own. Written here and only here, from the scope readback two
    # statements above — the same value that was just published to.
    _record_shape_cache_key(rc, label, cache_key)
    if _pb_key_recorded:
        _record_shape_key_in_hash(
            rc, FEED_PREWARM_PAGE_BASE_KEYS_KEY, label, _pb_key_recorded
        )
    if (
        isinstance(_mach_pub_res, dict)
        and _mach_pub_res.get("outcome") == "ok"
        and _mach_pub_res.get("page_base_key")
    ):
        _record_shape_key_in_hash(
            rc,
            FEED_PREWARM_MACHINERY_KEYS_KEY,
            label,
            str(_mach_pub_res["page_base_key"]),
        )
    # #3315: and carry forward WHAT IT RENDERED, so the hourly price sweep can
    # select on "a reader is looking at this" instead of on a volume floor that
    # stood in for it. Every shape here is `offset = 0`, so this set IS page one.
    # Written from the published payload by the writer that built it, for the
    # same reason the cache key is: it is the route's own answer and cannot
    # disagree with what a reader is served. Never raises.
    record_served_market_ids(rc, label, market_ids_in_feed_payload(payload))
    # #3841: LOUD when this publication is the one the ceiling exists to stop.
    # `stale_ttl` is the window just stamped and `_artifact_age_s` is what the
    # inputs had already spent, so their SUM is the oldest total content age a
    # reader can be served off this entry. Past the ceiling, say so by name — the
    # rail reporting `outcome: ok` while publishing an over-age live page is the
    # "it returned is not it worked" shape (gotcha #53), and the ~3-minute log
    # buffer is why the number also rides the report below.
    #
    # 🔴 THE THRESHOLD IS THE RESERVE, NOT THE CEILING, AND THE DIFFERENCE IS THE
    # WHOLE FINDING. `PERIOD + BUDGET + MIN_HEADROOM == 60 == CEILING` exactly, so
    # `age + stale_ttl > CEILING` is true for ANY age above zero — including the
    # milliseconds every healthy pass spends between the artifact's origin and
    # this line. Written that way the rail warns on every live publication, which
    # is an alarm nobody reads rather than an instrument; CI caught exactly that
    # (`test_a_page_within_the_ceiling_is_not_warned_about`, red on a loaded
    # runner and green on this laptop, which is the flakiest possible way to
    # learn it). `FEED_LIVE_REPUBLISH_MIN_HEADROOM_S` is the seconds of slack the
    # rail already holds for beat lateness, so an age below it is inside
    # tolerance the system has explicitly reserved, while an age above it cannot
    # be explained by elapsed build time and is a page the ceiling exists to
    # stop. A constant already sized against measurement (LAT-P179: 1.4s worst
    # observed lateness over 21 samples, so ~7x it), not a number chosen here.
    if _slice_live and _artifact_age_s is not None:
        _total_age_s = _artifact_age_s + stale_ttl
        if _artifact_age_s > FEED_LIVE_REPUBLISH_MIN_HEADROOM_S:
            logger.warning(
                "Feed pre-warm published a LIVE %s built from %.1fs-old shared "
                "inputs under a %ds window — a reader may be served %.1fs of "
                "total content age against a %ds ceiling (#3841)",
                label,
                _artifact_age_s,
                stale_ttl,
                _total_age_s,
                FEED_RESPONSE_STALE_TTL_LIVE_SECONDS,
            )
    logger.info(
        "Pre-warmed %s feed in %.1fs (%d items, ttl=%ds, stale=%ds, live=%s, "
        "artifact_age=%ss)",
        label,
        duration_s,
        len(items),
        ttl,
        stale_ttl,
        live,
        _artifact_age_s,
    )
    _ok_result = {
        "outcome": "ok",
        "duration_s": duration_s,
        "items": len(items),
        "live": live,
        # #3841's missing number, on the report `/api/admin/feed-live-prewarm/last`
        # serves. `None` means the route stamped no `built_at` and is reported as
        # such rather than as a zero — an unmeasured age and a measured zero are
        # the two answers this issue turns on, and #3841 is only a footnote if the
        # zero is the MEASURED one (gotcha #53 / the empty-200 rule, #53).
        "artifact_age_s": _artifact_age_s,
    }
    if _opening_report is not None:
        _ok_result["opening"] = _opening_report
    try:
        _publish_derived_siblings_from_parent(
            rc,
            parent_label=label,
            parent_payload=payload,
            request_scope=request.scope,
            duration_s=duration_s,
            artifact_age_s=_artifact_age_s,
            killed_slugs=_shape_killed_slugs,
        )
    except Exception as exc:
        _spec = _PREWARM_DERIVED_SIBLINGS_VAR.get()
        _child_labels = (
            ",".join(str(cs.get("label") or "") for cs in _spec[0] if cs.get("label"))
            if _spec is not None and _spec[0]
            else "<unknown>"
        )
        logger.warning(
            "Feed pre-warm failed deriving sibling(s) %s from parent %s; "
            "parent already published and fallback will build directly: %s",
            _child_labels,
            label,
            exc,
        )
    return _ok_result


async def _prewarm_grouped_feed_shape(
    shape: dict, rc, *, deadline_s: float = FEED_PREWARM_PASS_BUDGET_S
) -> dict:
    """Rebuild and publish ONE ``/api/futures/grouped-feed`` shape. Never raises.

    Unlike the feed warmer this one does NOT publish anything itself — it calls
    the route with the pre-warm scope marker set, and the ROUTE writes its own
    cache on the way out. That is deliberate and it is the stronger arrangement:
    with exactly one writer, the warmed key cannot drift from the read key, which
    is the defect class LAT-P001 closed for the feed and LAT-P099 then hit anyway
    from the other direction. The marker only suppresses the READ, so the warmer
    always rebuilds instead of re-publishing an ageing payload forever.
    """
    import asyncio
    import time as _time

    from fastapi import Response

    from app.tasks.base import get_task_session
    from app.routes.futures import grouped_feed
    from app.utils.grouped_feed_cache import GROUPED_FEED_PREWARM_SCOPE_KEY

    label = shape["label"]
    started = _time.monotonic()
    request = _build_prewarm_request(GROUPED_FEED_PREWARM_SCOPE_KEY)
    try:
        response = Response()
        async with get_task_session() as db:
            payload = await asyncio.wait_for(
                grouped_feed(
                    request=request,
                    response=response,
                    category=shape["category"],
                    sport=shape["sport"],
                    sports_only=shape["sports_only"],
                    limit=shape["limit"],
                    db=db,
                ),
                timeout=deadline_s,
            )
    except asyncio.TimeoutError:
        logger.error(
            "Grouped-feed pre-warm TIMEOUT for %s after %.1fs — the request path "
            "will rebuild cold (LAT-P100)",
            label,
            deadline_s,
        )
        return {
            "outcome": "timeout",
            "duration_s": round(_time.monotonic() - started, 1),
        }
    except Exception as exc:
        logger.exception("Grouped-feed pre-warm failed for %s", label)
        return {
            "outcome": "error",
            "duration_s": round(_time.monotonic() - started, 1),
            "error": str(exc)[:200],
        }

    duration_s = round(_time.monotonic() - started, 1)
    items = (payload or {}).get("feed") or [] if isinstance(payload, dict) else []
    if not items:
        # The route refuses to publish an empty feed for the same reason: an empty
        # read must not become shared truth for three minutes.
        logger.warning(
            "Grouped-feed pre-warm produced an EMPTY feed for %s — keeping "
            "last-good",
            label,
        )
        return {"outcome": "empty", "duration_s": duration_s}

    timings = response.headers.get("Server-Timing") if label == "grouped_web" else None
    logger.info(
        "Pre-warmed grouped-feed %s in %.1fs (%d items)%s",
        label,
        duration_s,
        len(items),
        f" — {timings}" if timings else "",
    )
    return {"outcome": "ok", "duration_s": duration_s, "items": len(items)}


def _prewarm_targets() -> list[tuple[str, object]]:
    """Every warm target in the pass, as ``(label, callable)`` pairs.

    One list so ONE budget covers all of them. Feed shapes and grouped-feed
    shapes warm different routes and publish through different writers, but they
    compete for the same two minutes, and a budget that only knows about some of
    the work it is bounding is not a budget.
    """
    import functools

    targets: list[tuple[str, object]] = [
        (s["label"], functools.partial(_prewarm_feed_shape, dict(s)))
        for s in FEED_PREWARM_SHAPES
    ]
    grouped_targets = [
        (s["label"], functools.partial(_prewarm_grouped_feed_shape, dict(s)))
        for s in GROUPED_FEED_PREWARM_SHAPES
    ]
    # A release can invalidate the shared grouped cache. Warm the reader's
    # Sports key before the other builds spend this pass's time budget.
    web_grouped, *other_grouped = grouped_targets
    return [web_grouped, *targets, *other_grouped]


async def _prewarm_discover_feed_responses():
    """Keep the anonymous Discover + Sports first-paint responses warm.

    Bounded by ONE pass wall budget (LAT-P100), kill-switchable, and it never
    replaces a good cached payload with a degraded or empty one. Each target is
    independent: one failing must not stop the others from being warmed, and a
    slow one must not be able to eat the budget of the ones behind it below one
    build's floor — see `_prewarm_feed_target_deadline` (#10221).
    """
    import time as _time
    from datetime import datetime, timezone

    from app.tasks.redis_state import get_redis_client

    rc = get_redis_client()

    try:
        raw_enabled = rc.get(FEED_PREWARM_ENABLED_KEY)
        if raw_enabled is not None:
            value = (
                raw_enabled.decode()
                if isinstance(raw_enabled, (bytes, bytearray))
                else raw_enabled
            )
            if str(value).strip() == "0":
                logger.info("Discover feed pre-warm skipped — kill switch off")
                return "disabled"
    except Exception:
        logger.debug("feed pre-warm kill-switch read failed", exc_info=True)

    from app.utils.feed_cache import FEED_PREWARM_MIN_VIABLE_BUILD_S

    # #12529: Warm public machinery groupings BEFORE the feed-shape loop so the
    # very first `discover` and `discover_native` builds splice warm Redis copies
    # in pure Python (<5 ms) instead of hitting `incomplete` on a cold pass.
    # #14353: Each machinery-capable `_prewarm_feed_shape` refreshes killed slugs from
    # Postgres on its own DB session and passes `killed_slugs=` directly to the publish.
    machinery_public_result = await _prewarm_machinery_roundups(
        deadline_s=15.0, stage="public", rc=rc
    )

    targets = _prewarm_targets()
    budget_left = FEED_PREWARM_PASS_BUDGET_S
    shapes: dict[str, dict] = {}
    for index, (label, warm) in enumerate(targets):
        # #10221: reserve a build's floor for each target behind, not a 1/N
        # slice — see `_prewarm_feed_target_deadline`.
        deadline_s = _prewarm_feed_target_deadline(
            budget_left, len(targets) - index, FEED_PREWARM_MIN_VIABLE_BUILD_S
        )
        started = _time.monotonic()
        shapes[label] = await warm(rc, deadline_s=deadline_s)
        budget_left = max(0.0, budget_left - (_time.monotonic() - started))

    # Warm preview groupings AFTER public shapes so preview work never delays
    # public Discover, then expose combined summary on the feed-prewarm report.
    machinery_preview_result = await _prewarm_machinery_roundups(
        deadline_s=10.0, stage="preview", rc=rc
    )
    if machinery_public_result.get("outcome") == "disabled":
        machinery_result = machinery_public_result
    else:
        combined_slugs = {
            **(machinery_public_result.get("slugs") or {}),
            **(machinery_preview_result.get("slugs") or {}),
        }
        machinery_result = {
            "outcome": (
                "ok"
                if (
                    machinery_public_result.get("outcome") == "ok"
                    or machinery_preview_result.get("outcome") == "ok"
                )
                else machinery_public_result.get("outcome", "empty")
            ),
            "warmed": int(machinery_public_result.get("warmed") or 0)
            + int(machinery_preview_result.get("warmed") or 0),
            "slugs": combined_slugs,
        }

    # Warm upcoming Sports tab days (+1..+3 PT/ET) while cache TTL is missing
    # or nearing expiry so readers tapping Tomorrow / weekend never hit cold DB
    # scans (#14515). Draws only from remaining `budget_left` inside
    # `FEED_PREWARM_PASS_BUDGET_S` so worst-case beat cost never grows.
    sports_day_budget_s = min(15.0, max(0.0, budget_left))
    if sports_day_budget_s >= 1.0:
        sports_day_started = _time.monotonic()
        try:
            sports_day_result = await _prewarm_sports_day_upcoming(
                deadline_s=sports_day_budget_s, rc=rc
            )
        except Exception:
            logger.exception("Sports-day upcoming pre-warm failed")
            sports_day_result = {"outcome": "error", "terminal": "failed", "warmed": 0, "skipped": 0, "failed": 1}
        budget_left = max(0.0, budget_left - (_time.monotonic() - sports_day_started))
    else:
        sports_day_result = {
            "outcome": "budget_exhausted",
            "terminal": "partial",
            "warmed": 0,
            "skipped": 0,
            "failed": 0,
            "duration_s": 0.0,
        }

    report = {
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "shapes": shapes,
        "pass_budget_s": FEED_PREWARM_PASS_BUDGET_S,
        "budget_left_s": round(budget_left, 1),
    }
    if machinery_result.get("outcome") != "disabled":
        report["machinery"] = machinery_result
    report["sports_day"] = sports_day_result
    _LAST_SPORTS_DAY_PREWARM_RESULT.set(sports_day_result)
    try:
        rc.setex(
            FEED_PREWARM_STATUS_KEY,
            FEED_PREWARM_STATUS_TTL,
            json.dumps(report, default=str),
        )
    except Exception:
        logger.debug("feed pre-warm status write failed", exc_info=True)

    return sum(1 for s in shapes.values() if s.get("outcome") == "ok")


async def _prewarm_sports_day_upcoming(
    deadline_s: float = 20.0,
    *,
    rc: object | None = None,
) -> dict:
    """Keep yesterday (-1) and tomorrow..+3 Sports-day caches warm for major US timezones (#14515).

    Uses ``get_sports_day_feed`` directly (single writer -> identical cache key
    and payload shape), skips keys whose remaining Redis TTL still exceeds
    ``SPORTS_DAY_FUTURE_PREWARM_MIN_TTL_SECONDS``, and bounds total wall time
    to ``deadline_s``. Never raises.
    """
    import asyncio
    from datetime import datetime, timedelta, timezone
    import time as _time
    from zoneinfo import ZoneInfo

    from fastapi import Response

    from app.routes.feed import get_sports_day_feed
    from app.tasks.base import get_task_session
    from app.utils.sports_day_feed import (
        SPORTS_DAY_FUTURE_PREWARM_MIN_TTL_SECONDS,
        SPORTS_DAY_PREWARM_DAY_OFFSETS,
        SPORTS_DAY_PREWARM_SCOPE_KEY,
        SPORTS_DAY_PREWARM_TIMEZONES,
        resolve_sports_day_window,
        sports_day_cache_key,
    )

    sync_rc = rc
    if sync_rc is None:
        try:
            from app.tasks.redis_state import get_redis_client

            sync_rc = get_redis_client()
        except Exception:  # noqa: BLE001 — test environments without Redis
            sync_rc = None

    started = _time.monotonic()
    now_utc = datetime.now(timezone.utc)
    seen_keys: set[str] = set()
    cold_targets: list[tuple[int, Any, str, str]] = []
    warmed = 0
    skipped = 0
    failed = 0

    for tz_name in SPORTS_DAY_PREWARM_TIMEZONES:
        local_today = now_utc.astimezone(ZoneInfo(tz_name)).date()
        for offset in SPORTS_DAY_PREWARM_DAY_OFFSETS:
            target_day = (local_today + timedelta(days=offset)).isoformat()
            window = resolve_sports_day_window(target_day, tz=tz_name, now=now_utc)
            cache_key = sports_day_cache_key(window)
            if cache_key in seen_keys:
                continue
            seen_keys.add(cache_key)

            if sync_rc is not None:
                try:
                    raw_ttl = sync_rc.ttl(cache_key)
                except Exception:  # noqa: BLE001
                    raw_ttl = -1
                if (
                    isinstance(raw_ttl, (int, float))
                    and not isinstance(raw_ttl, bool)
                    and raw_ttl >= SPORTS_DAY_FUTURE_PREWARM_MIN_TTL_SECONDS
                ):
                    skipped += 1
                    continue

            cold_targets.append((len(cold_targets), window, tz_name, cache_key))

    if len(cold_targets) > 1:
        from app.utils.sports_day_feed import count_sports_day_events_for_windows

        try:
            async with get_task_session() as count_db:
                counts_by_key = await asyncio.wait_for(
                    count_sports_day_events_for_windows(
                        count_db,
                        [t[1] for t in cold_targets],
                        now=now_utc,
                    ),
                    timeout=min(3.0, max(0.5, deadline_s - (_time.monotonic() - started))),
                )
            cold_targets.sort(
                key=lambda item: (-int(counts_by_key.get(item[3], 0)), item[0])
            )
        except Exception:  # noqa: BLE001 — ordering optimisation never blocks warming
            logger.debug("Sports-day pre-warm busiest-first count failed", exc_info=True)

    for _order_idx, window, tz_name, _cache_key in cold_targets:
        remaining = deadline_s - (_time.monotonic() - started)
        if remaining < 1.0:
            duration_s = round(_time.monotonic() - started, 2)
            if failed > 0 and warmed == 0:
                terminal = "failed"
                logger.error(
                    "Sports-day upcoming pre-warm FAILED before finishing budget: "
                    "0 keys filled, %d failed (skipped=%d, duration_s=%.2f)",
                    failed,
                    skipped,
                    duration_s,
                )
            elif failed > 0 or (warmed == 0 and skipped == 0):
                terminal = "partial"
            else:
                terminal = "complete"
            return {
                "outcome": "budget_exhausted",
                "terminal": terminal,
                "warmed": warmed,
                "skipped": skipped,
                "failed": failed,
                "duration_s": duration_s,
            }

        req = _build_prewarm_request(SPORTS_DAY_PREWARM_SCOPE_KEY)
        resp = Response()
        try:
            async with get_task_session() as db:
                await asyncio.wait_for(
                    get_sports_day_feed(
                        request=req,
                        response=resp,
                        day=window.day_iso,
                        tz=tz_name,
                        utc_offset_minutes=None,
                        tz_offset_minutes=None,
                        sport=None,
                        db=db,
                    ),
                    timeout=remaining,
                )
            warmed += 1
        except asyncio.TimeoutError:
            failed += 1
            logger.warning(
                "Sports-day upcoming pre-warm TIMEOUT for %s (%s) after %.1fs",
                window.day_iso,
                tz_name,
                remaining,
            )
            continue
        except Exception as exc:  # noqa: BLE001 — bounded helper never raises
            failed += 1
            logger.warning(
                "Sports-day upcoming pre-warm failed for %s (%s): %s",
                window.day_iso,
                tz_name,
                exc,
            )
            continue

    duration_s = round(_time.monotonic() - started, 2)
    if failed > 0 and warmed == 0:
        outcome = "failed"
        terminal = "failed"
        logger.error(
            "Sports-day upcoming pre-warm FAILED: 0 keys filled, %d failed (skipped=%d, duration_s=%.2f)",
            failed,
            skipped,
            duration_s,
        )
    elif failed > 0:
        outcome = "partial"
        terminal = "partial"
    else:
        outcome = "ok"
        terminal = "complete"

    return {
        "outcome": outcome,
        "terminal": terminal,
        "warmed": warmed,
        "skipped": skipped,
        "failed": failed,
        "duration_s": duration_s,
    }


async def _prewarm_machinery_roundups(
    deadline_s: float = 25.0,
    *,
    slugs: list[str] | set[str] | tuple[str, ...] | None = None,
    stage: str | None = None,
    rc: object | None = None,
    enforce_wall_budget: bool = False,
) -> dict:
    """Warm registered `machinery-*` roundup caches into shared Redis in parallel."""
    import asyncio
    import time as _time

    from app.routes.containers import containers_read_enabled
    from app.tasks.base import get_task_session
    from app.utils.container_machinery import container_machinery_enabled
    from app.utils.roundup_containers import (
        ROUNDUP_PRODUCERS,
        _is_machinery_producer_slug,
        _roundup_payload_has_live_event,
        ensure_optional_roundup_candidates,
        evaluate_roundup_producer,
        store_roundup_cache_sync,
        store_roundup_clean_empty_sync,
        store_roundup_settled_retired_sync,
        verify_roundup_cache_sync,
    )

    if not container_machinery_enabled() or not containers_read_enabled():
        return {"outcome": "disabled", "warmed": 0}

    sync_rc = rc
    if sync_rc is None:
        try:
            from app.tasks.redis_state import get_redis_client

            sync_rc = get_redis_client()
        except Exception:  # noqa: BLE001 — test environments without Redis
            sync_rc = None

    ensure_optional_roundup_candidates()
    slug_filter = set(slugs) if slugs is not None else None
    all_machinery = [
        p
        for p in ROUNDUP_PRODUCERS.values()
        if _is_machinery_producer_slug(p.slug)
        and (p.enabled is None or p.enabled())
        and (slug_filter is None or p.slug in slug_filter)
    ]
    if slug_filter is not None:
        public_producers = all_machinery
        preview_producers = []
    elif stage == "public":
        public_producers = [
            p for p in all_machinery if getattr(p, "stage", "public") == "public"
        ]
        preview_producers = []
    elif stage == "preview":
        public_producers = []
        preview_producers = [
            p for p in all_machinery if getattr(p, "stage", "public") == "preview"
        ]
    else:
        public_producers = [
            p for p in all_machinery if getattr(p, "stage", "public") == "public"
        ]
        preview_producers = [
            p for p in all_machinery if getattr(p, "stage", "public") == "preview"
        ]
    producers = [*public_producers, *preview_producers]
    if not producers:
        return {"outcome": "empty", "warmed": 0, "slugs": {}}

    wall_started = _time.monotonic()
    max_conc = max(1, int(_PREWARM_MACHINERY_CONCURRENCY_VAR.get() or 3))
    use_wall_budget = bool(enforce_wall_budget or _PREWARM_MACHINERY_WALL_BUDGET_VAR.get())
    db_sem = asyncio.Semaphore(max_conc)

    async def _warm_one(prod) -> tuple[str, dict]:
        t0 = _time.monotonic()
        try:
            async with db_sem:
                if use_wall_budget:
                    rem = deadline_s - (_time.monotonic() - wall_started)
                    if rem < 0.5:
                        return prod.slug, {
                            "outcome": "skipped_no_time",
                            "elapsed_ms": 0.0,
                            "live": False,
                            "redis_written": False,
                            "redis_read_back": False,
                            "redis_ttl_s": None,
                        }
                    item_timeout = rem
                else:
                    item_timeout = deadline_s
                async with get_task_session(
                    statement_timeout_ms=max(1000, int(item_timeout * 1000))
                ) as db:
                    import inspect as _inspect

                    eval_meta: dict[str, Any] = {}
                    eval_kwargs: dict[str, Any] = {"force_refresh": True}
                    if "outcome_meta" in _inspect.signature(evaluate_roundup_producer).parameters:
                        eval_kwargs["outcome_meta"] = eval_meta
                    fi, cp = await asyncio.wait_for(
                        evaluate_roundup_producer(prod, db, **eval_kwargs),
                        timeout=item_timeout,
                    )
                    elapsed_ms = round((_time.monotonic() - t0) * 1000.0, 1)
                    ok = fi is not None and cp is not None
                    redis_written = False
                    redis_read_back = False
                    redis_ttl_s = None
                    outcome_label = "ok" if ok else "refused"
                    if ok and sync_rc is not None:
                        redis_written = store_roundup_cache_sync(
                            sync_rc, prod.slug, _time.time(), fi, cp
                        )
                        if redis_written:
                            redis_read_back, redis_ttl_s = verify_roundup_cache_sync(
                                sync_rc, prod.slug
                            )
                    elif not ok and cp is not None and eval_meta.get("settled_retired") is True:
                        outcome_label = "settled_retired"
                        if sync_rc is not None:
                            redis_written = store_roundup_settled_retired_sync(
                                sync_rc,
                                prod.slug,
                                _time.time(),
                                cp,
                                reason=eval_meta.get("reason") or "all_members_settled",
                                fixed_members=bool(eval_meta.get("fixed_members")),
                                long_skip=bool(eval_meta.get("long_skip")),
                            )
                    elif not ok and eval_meta.get("clean_empty") is True:
                        # #13183: strictly opt-in clean-empty marker. Only recorded
                        # when `evaluate_roundup_producer` positively confirms a clean
                        # empty result (never on SUSPENDED kinds, served-card licence
                        # violations, transient refusals, timeouts, or errors).
                        outcome_label = "clean_empty"
                        if sync_rc is not None:
                            redis_written = store_roundup_clean_empty_sync(
                                sync_rc,
                                prod.slug,
                                _time.time(),
                                reason=eval_meta.get("reason"),
                            )
                            if redis_written:
                                redis_read_back, redis_ttl_s = verify_roundup_cache_sync(
                                    sync_rc, prod.slug, allow_clean_empty=True
                                )
                    return prod.slug, {
                        "outcome": outcome_label,
                        "reason": eval_meta.get("reason"),
                        "elapsed_ms": elapsed_ms,
                        "live": bool(_roundup_payload_has_live_event(cp)) if ok else False,
                        "redis_written": redis_written,
                        "redis_read_back": redis_read_back,
                        "redis_ttl_s": redis_ttl_s,
                    }
        except asyncio.TimeoutError:
            elapsed_ms = round((_time.monotonic() - t0) * 1000.0, 1)
            logger.warning(
                "Machinery roundup pre-warm timeout for %s after %.1fs",
                prod.slug,
                deadline_s,
            )
            return prod.slug, {
                "outcome": "timeout",
                "elapsed_ms": elapsed_ms,
                "live": False,
                "redis_written": False,
                "redis_read_back": False,
                "redis_ttl_s": None,
            }
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = round((_time.monotonic() - t0) * 1000.0, 1)
            logger.warning("Machinery roundup pre-warm failed for %s: %s", prod.slug, exc)
            return prod.slug, {
                "outcome": "error",
                "elapsed_ms": elapsed_ms,
                "live": False,
                "redis_written": False,
                "redis_read_back": False,
                "redis_ttl_s": None,
            }

    # Warm public groupings first so their Redis copies are never delayed by or
    # competing for DB connections with slower stage="preview" groupings, then
    # warm preview groupings so `/api/feed?machinery=preview` and preview pages
    # hit warm Redis under the 3.5s read-time preview limit (Fable Nov 20 call).
    public_pairs = (
        await asyncio.gather(*(_warm_one(p) for p in public_producers))
        if public_producers
        else []
    )
    preview_pairs = (
        await asyncio.gather(*(_warm_one(p) for p in preview_producers))
        if preview_producers
        else []
    )
    results = dict([*public_pairs, *preview_pairs])
    wall_ms = round((_time.monotonic() - wall_started) * 1000.0, 1)
    total_db_ms = round(sum(float(v.get("elapsed_ms") or 0.0) for v in results.values()), 1)
    warmed = sum(1 for v in results.values() if v.get("outcome") == "ok")
    redis_written_n = sum(1 for v in results.values() if v.get("redis_written"))
    redis_read_back_n = sum(1 for v in results.values() if v.get("redis_read_back"))
    logger.info(
        "Machinery roundup pre-warm finished: %d/%d ok redis_written=%d/%d redis_read_back=%d/%d wall_ms=%.1f total_db_ms=%.1f (%s)",
        warmed,
        len(producers),
        redis_written_n,
        len(producers),
        redis_read_back_n,
        len(producers),
        wall_ms,
        total_db_ms,
        {k: f"{v['outcome']}:{v['elapsed_ms']}ms" for k, v in results.items()},
    )
    return {
        "outcome": "ok" if warmed else "empty",
        "warmed": warmed,
        "redis_written": redis_written_n,
        "redis_read_back": redis_read_back_n,
        "wall_ms": wall_ms,
        "total_db_ms": total_db_ms,
        "slugs": results,
    }


def _live_machinery_slugs(rc) -> set[str]:
    """Read `MACHINERY_LIVE_SLUGS_KEY` from Redis; fails open to empty set."""
    from app.utils.roundup_containers import MACHINERY_LIVE_SLUGS_KEY

    try:
        raw = rc.hgetall(MACHINERY_LIVE_SLUGS_KEY)
    except Exception:
        logger.debug("machinery live-slugs read failed", exc_info=True)
        return set()
    if not raw:
        return set()
    out: set[str] = set()
    for k in raw:
        slug = k.decode("utf-8") if isinstance(k, (bytes, bytearray)) else str(k)
        if slug:
            out.add(slug)
    return out


def _load_machinery_snapshots(
    rc,
    producers,
    *,
    extra_keys: tuple[str, ...] = (),
) -> tuple[dict[str, dict | None], dict[str, Any]]:
    """Read and parse all public machinery Redis snapshots (+ optional extra keys) in one mget (#13445)."""
    from app.utils.roundup_containers import _redis_cache_key

    snap_cache = _PREWARM_MACHINERY_SNAPSHOT_CACHE_VAR.get()
    cache_key = (id(rc), tuple(p.slug for p in producers), tuple(extra_keys))
    if snap_cache is not None and cache_key in snap_cache:
        return snap_cache[cache_key]

    prod_keys = [_redis_cache_key(p.slug) for p in producers]
    keys = [*prod_keys, *extra_keys]
    raws = _redis_mget_safe(rc, keys)
    if raws is None:
        raws = [rc.get(k) if hasattr(rc, "get") else None for k in keys]

    n_prods = len(producers)
    parsed_by_slug: dict[str, dict | None] = {}
    for prod, raw in zip(producers, raws[:n_prods]):
        if not raw:
            parsed_by_slug[prod.slug] = None
            continue
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="ignore")
        if not isinstance(raw, str):
            parsed_by_slug[prod.slug] = None
            continue
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed_by_slug[prod.slug] = None
            continue
        parsed_by_slug[prod.slug] = parsed if isinstance(parsed, dict) else None

    extras_raw = {k: v for k, v in zip(extra_keys, raws[n_prods:])}
    result = (parsed_by_slug, extras_raw)
    if snap_cache is not None:
        snap_cache[cache_key] = result
    return result


def _publish_machinery_feed_from_prewarm_base(
    rc,
    *,
    mach_base: dict,
    label: str,
    killed_slugs: frozenset[str] | set[str] | None = None,
    killed_member_sets: dict[str, frozenset[int]] | None = None,
) -> dict:
    """Splice cached machinery groupings onto a freshly built Discover base via sync Redis (#12288).

    Pure-Python + sync Redis only (zero DB queries, <5 ms). Keeps both the
    `machinery=1` offset-0 response key AND the `:machinery` page base warm on
    every prewarm beat (120s background + 30s live) while leaving the plain
    1.0.6-safe response key and page base byte-for-byte untouched.
    """
    import copy
    import time as _time
    from datetime import datetime, timezone

    from app.routes.containers import containers_read_enabled
    from app.utils.container_machinery import container_machinery_enabled
    from app.utils.container_nfl_leaders_cache import (
        WEEK_LEADERS_DISCOVER_KEY,
        decode_week_leader_card,
        week_prop_leaders_licensed,
    )
    from app.utils.feed_cache import (
        FEED_MACHINERY_SPARE_MAX_AGE_SECONDS,
        dumps_feed_cache,
        feed_page_base_built_at,
        feed_page_base_last_good_max_age_s,
        keep_newer_spare,
        payload_contains_live_event,
        strip_live_and_started_items_for_last_good,
    )
    from app.utils.machinery_auto_promote import filter_machinery_groupings_by_gate
    from app.utils.machinery_proposal_feedback import (
        MACHINERY_KILLED_SLUGS_KEY,
        MACHINERY_KILLED_STATE_KEY,
        parse_killed_machinery_grouping_slugs_raw,
        parse_killed_machinery_state_raw,
    )
    from app.utils.roundup_containers import (
        ROUNDUP_MACHINERY_NON_LIVE_STALE_TTL_S,
        ROUNDUP_PRODUCERS,
        _is_machinery_producer_slug,
        _roundup_effective_keep_seconds,
        _roundup_payload_has_live_event,
        ensure_optional_roundup_candidates,
        render_machinery_prewarm_bundle,
    )

    if not container_machinery_enabled() or not containers_read_enabled():
        return {"outcome": "disabled"}

    ensure_optional_roundup_candidates()
    candidate_machinery = [
        p
        for p in ROUNDUP_PRODUCERS.values()
        if _is_machinery_producer_slug(p.slug)
        and (p.enabled is None or p.enabled())
    ]
    leaders_licensed = week_prop_leaders_licensed()
    if not candidate_machinery and not leaders_licensed:
        return {"outcome": "empty"}

    extra_keys = (
        ()
        if killed_slugs is not None
        else (MACHINERY_KILLED_SLUGS_KEY, MACHINERY_KILLED_STATE_KEY)
    )
    if leaders_licensed:
        extra_keys += (WEEK_LEADERS_DISCOVER_KEY,)
    redis_read_ok = True
    try:
        parsed_by_slug, extras_raw = _load_machinery_snapshots(
            rc,
            candidate_machinery,
            extra_keys=extra_keys,
        )
    except Exception:
        logger.warning(
            "Machinery snapshot read failed in %s; failing closed on auto-promotion",
            label,
            exc_info=True,
        )
        return {"outcome": "error"}

    killed_state_ok = True
    if killed_slugs is not None:
        resolved_killed = frozenset(str(s) for s in killed_slugs if s)
        resolved_killed_members = dict(killed_member_sets or {})
    else:
        raw_state = extras_raw.get(MACHINERY_KILLED_STATE_KEY)
        if raw_state is not None:
            resolved_killed, resolved_killed_members, killed_state_ok = (
                parse_killed_machinery_state_raw(raw_state)
            )
        else:
            raw_legacy = extras_raw.get(MACHINERY_KILLED_SLUGS_KEY)
            if raw_legacy is not None:
                resolved_killed = parse_killed_machinery_grouping_slugs_raw(raw_legacy)
            else:
                resolved_killed = frozenset()
            resolved_killed_members = {}
            killed_state_ok = redis_read_ok
    all_machinery = [p for p in candidate_machinery if p.slug not in resolved_killed]
    producers = [
        p for p in all_machinery if getattr(p, "stage", "public") != "preview"
    ]
    preview_producers = [
        p for p in all_machinery if getattr(p, "stage", "public") == "preview"
    ]
    if not producers and not preview_producers and not leaders_licensed:
        return {"outcome": "empty"}
    produced: list[dict] = []
    clean_empty_slugs: list[str] = []
    clean_empty_reasons: dict[str, str] = {}
    absent_slugs: list[str] = []
    oldest_live_built_at: float | None = None
    now_ts = _time.time()

    def _collect_snapshot(prod, *, best_effort: bool) -> None:
        nonlocal oldest_live_built_at
        parsed = parsed_by_slug.get(prod.slug)
        if not isinstance(parsed, dict):
            if not best_effort:
                absent_slugs.append(prod.slug)
            return
        built_at = parsed.get("built_at")
        if not isinstance(built_at, (int, float)):
            if not best_effort:
                absent_slugs.append(prod.slug)
            return
        raw_stale_ttl = parsed.get("stale_ttl_s")
        stored_stale_ttl = (
            float(raw_stale_ttl) if isinstance(raw_stale_ttl, (int, float)) else None
        )
        age_s = max(0.0, now_ts - float(built_at))
        if parsed.get("clean_empty") is True:
            lifetime_s = float(
                stored_stale_ttl or ROUNDUP_MACHINERY_NON_LIVE_STALE_TTL_S
            )
            if age_s >= lifetime_s:
                if not best_effort:
                    # #13183: a clean-empty marker older than its lifetime is treated as absent.
                    absent_slugs.append(prod.slug)
                return
            clean_empty_slugs.append(prod.slug)
            clean_empty_reasons[prod.slug] = str(
                parsed.get("clean_empty_reason") or "unspecified"
            )
            return
        fi = parsed.get("feed_item")
        cp = parsed.get("container_payload")
        if not isinstance(fi, dict) or not isinstance(cp, dict):
            if not best_effort:
                absent_slugs.append(prod.slug)
            return
        # #13184 follow-up: apply the serve-time clock rule to groupings' own kept copies.
        keep_s = _roundup_effective_keep_seconds(
            prod.slug,
            cp,
            now_ts=now_ts,
            stored_stale_ttl=stored_stale_ttl,
        )
        if age_s >= keep_s:
            if not best_effort:
                absent_slugs.append(prod.slug)
            return
        if _roundup_payload_has_live_event(cp):
            if oldest_live_built_at is None or float(built_at) < oldest_live_built_at:
                oldest_live_built_at = float(built_at)
        produced.append(copy.deepcopy(fi))

    for prod in producers:
        _collect_snapshot(prod, best_effort=False)
    for prod in preview_producers:
        _collect_snapshot(prod, best_effort=True)

    # All-or-nothing against failed/absent groupings (#12288, #13183):
    # publish when every registered grouping is either active OR cleanly empty
    # within its lifetime; keep refusing when any grouping is absent or failed.
    if absent_slugs:
        logger.warning(
            "Skipping machinery Discover pre-warm for %s: %d/%d groupings absent/failed (%s); "
            "active=%d clean_empty=%d",
            label,
            len(absent_slugs),
            len(producers),
            ", ".join(absent_slugs),
            len(produced),
            len(clean_empty_slugs),
        )
        return {
            "outcome": "incomplete",
            "have": len(produced),
            "clean_empty": len(clean_empty_slugs),
            "absent": absent_slugs,
            "need": len(producers),
        }

    if leaders_licensed and killed_state_ok:
        week_card = decode_week_leader_card(
            extras_raw.get(WEEK_LEADERS_DISCOVER_KEY), now_ts
        )
        if week_card is not None:
            produced.append(week_card)

    # Call 239 (#15196): single fail-closed promotion gate before splicing onto public Discover.
    produced, _gate_decisions = filter_machinery_groupings_by_gate(
        produced,
        existing_feed_items=(mach_base.get("page_base_body") or {}).get("items") or (),
        killed_slugs=resolved_killed,
        killed_member_sets=resolved_killed_members,
        killed_state_ok=killed_state_ok,
        now=datetime.fromtimestamp(now_ts, tz=timezone.utc),
    )
    if not produced:
        return {"outcome": "empty"}

    bundle = render_machinery_prewarm_bundle(
        mach_base=mach_base,
        produced=produced,
        oldest_live_built_at=oldest_live_built_at,
        now_ts=now_ts,
    )
    if bundle is None:
        return {"outcome": "render_none"}

    m_ttl = int(bundle["ttl"])
    m_stale_ttl = int(bundle["stale_ttl"])
    write_entries = [
        (bundle["cache_key"], m_ttl, bundle["page_json"]),
        (f"{bundle['cache_key']}:stale", m_stale_ttl, bundle["page_json"]),
        (bundle["page_base_key"], m_ttl, bundle["page_base_json"]),
        (f"{bundle['page_base_key']}:stale", m_stale_ttl, bundle["page_base_json"]),
    ]
    if bundle.get("manifest_key") and bundle.get("manifest_json"):
        write_entries.append(
            (bundle["manifest_key"], int(bundle["manifest_ttl"]), bundle["manifest_json"])
        )
    _redis_setex_batch(rc, write_entries)

    # #16613: the spare a late reader gets. Without it such a reader got the plain
    # page's spare and lost every grouping. Live and started games are taken out, as
    # in the plain one. The page itself is out already, so a failure here is only a
    # late reader without groupings.
    spare_body = strip_live_and_started_items_for_last_good(
        json.loads(bundle["page_base_json"]), now=now_ts
    )
    spare_ttl = min(
        FEED_MACHINERY_SPARE_MAX_AGE_SECONDS,
        feed_page_base_last_good_max_age_s(live=payload_contains_live_event(spare_body)),
    )
    spare_origin = feed_page_base_built_at(spare_body)
    if spare_origin is not None:
        try:
            keep_newer_spare(
                rc,
                bundle["page_base_key"],
                dumps_feed_cache(spare_body),
                origin=spare_origin,
                ttl_s=spare_ttl,
            )
        except Exception:
            logger.warning("No spare kept of machinery Discover %s", label, exc_info=True)

    public_kind_count = len(producers) + int(leaders_licensed)
    if clean_empty_slugs:
        clean_empty_desc = ", ".join(
            f"{slug}({clean_empty_reasons.get(slug, 'unspecified')})"
            for slug in clean_empty_slugs
        )
        logger.info(
            "Pre-warmed machinery Discover %s (%d/%d groupings active, %d cleanly empty: %s, live=%s, ttl=%ds/%ds)",
            label,
            len(produced),
            public_kind_count,
            len(clean_empty_slugs),
            clean_empty_desc,
            bundle["live"],
            m_ttl,
            m_stale_ttl,
        )
    else:
        logger.info(
            "Pre-warmed machinery Discover %s (%d/%d groupings, live=%s, ttl=%ds/%ds)",
            label,
            len(produced),
            public_kind_count,
            bundle["live"],
            m_ttl,
            m_stale_ttl,
        )
    return {
        "outcome": "ok",
        "groupings": len(produced),
        "clean_empty": clean_empty_slugs,
        "clean_empty_reasons": clean_empty_reasons,
        "live": bundle["live"],
        "cache_key": bundle["cache_key"],
        "page_base_key": bundle["page_base_key"],
    }


def _partition_absent_machinery_slugs(
    rc, *, registered_slugs: list[str], exclude: set[str]
) -> tuple[list[str], list[str]]:
    """Split due non-live machinery slugs into ``(missing_or_expired, proactive_due_oldest_first)`` (#13445)."""
    import time as _time

    from app.utils.roundup_containers import (
        ROUNDUP_CACHE_TTL_S,
        ROUNDUP_MACHINERY_NON_LIVE_STALE_TTL_S,
        _redis_cache_key,
        _roundup_effective_keep_seconds,
    )

    candidates = [s for s in registered_slugs if s not in exclude]
    if not candidates:
        return [], []

    keys = [_redis_cache_key(s) for s in candidates]
    mget_vals = _redis_mget_safe(rc, keys)
    missing_or_expired: list[str] = []
    due_pairs: list[tuple[float, str]] = []
    now_ts = _time.time()
    has_get = callable(getattr(type(rc), "get", None)) or callable(getattr(rc, "get", None))

    for idx, slug in enumerate(candidates):
        key = keys[idx]
        try:
            if mget_vals is not None:
                raw = mget_vals[idx]
                if raw is None:
                    missing_or_expired.append(slug)
                    continue
            else:
                if not rc.exists(key):
                    missing_or_expired.append(slug)
                    continue
                if not has_get:
                    continue
                raw = rc.get(key)
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8", errors="ignore")
            if not isinstance(raw, str) or not raw.startswith("{"):
                missing_or_expired.append(slug)
                continue
            parsed = json.loads(raw)
            if not isinstance(parsed, dict) or not isinstance(
                parsed.get("built_at"), (int, float)
            ):
                missing_or_expired.append(slug)
                continue
            built_at = float(parsed["built_at"])
            age_s = max(0.0, now_ts - built_at)
            raw_stale = parsed.get("stale_ttl_s")
            stored_stale_ttl = (
                float(raw_stale) if isinstance(raw_stale, (int, float)) else None
            )
            if parsed.get("clean_empty") is True:
                lifetime_s = float(
                    stored_stale_ttl or ROUNDUP_MACHINERY_NON_LIVE_STALE_TTL_S
                )
                if age_s >= lifetime_s:
                    missing_or_expired.append(slug)
                continue
            fi = parsed.get("feed_item")
            cp = parsed.get("container_payload")
            if not isinstance(fi, dict) or not isinstance(cp, dict):
                missing_or_expired.append(slug)
                continue
            keep_s = _roundup_effective_keep_seconds(
                slug,
                cp,
                now_ts=now_ts,
                stored_stale_ttl=stored_stale_ttl,
            )
            if age_s >= keep_s:
                missing_or_expired.append(slug)
                continue
            soft_ttl = float(parsed.get("ttl_s") or ROUNDUP_CACHE_TTL_S)
            if age_s >= (0.70 * soft_ttl):
                due_pairs.append((age_s, slug))
        except Exception:
            logger.debug("machinery cache partition check failed for %s", slug, exc_info=True)
            missing_or_expired.append(slug)

    due_pairs.sort(key=lambda item: (-item[0], item[1]))
    return missing_or_expired, [slug for _, slug in due_pairs]


def _absent_machinery_slugs(rc, *, registered_slugs: list[str], exclude: set[str]) -> list[str]:
    """Return registered machinery slugs whose Redis cache entry is absent or due for proactive refresh (#12288)."""
    import time as _time

    from app.utils.roundup_containers import ROUNDUP_CACHE_TTL_S, _redis_cache_key

    candidates = [s for s in registered_slugs if s not in exclude]
    if not candidates:
        return []
    keys = [_redis_cache_key(s) for s in candidates]
    mget_vals = _redis_mget_safe(rc, keys)
    absent: list[str] = []
    now_ts = _time.time()
    for idx, slug in enumerate(candidates):
        key = keys[idx]
        try:
            if mget_vals is not None:
                raw = mget_vals[idx]
                if raw is None:
                    absent.append(slug)
                    continue
            else:
                if not rc.exists(key):
                    absent.append(slug)
                    continue
                if not hasattr(rc, "get"):
                    continue
                raw = rc.get(key)
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8", errors="ignore")
            if isinstance(raw, str) and raw.startswith("{"):
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and isinstance(
                    parsed.get("built_at"), (int, float)
                ):
                    soft_ttl = float(parsed.get("ttl_s") or ROUNDUP_CACHE_TTL_S)
                    if (now_ts - float(parsed["built_at"])) >= (0.70 * soft_ttl):
                        absent.append(slug)
        except Exception:
            logger.debug("machinery cache exists check failed for %s", slug, exc_info=True)
    return absent


def _machinery_trickle_cooled_down_slugs(rc: Any, slugs: list[str]) -> set[str]:
    """Return machinery slugs currently cooling down after a trickle timeout (#13445)."""
    if rc is None or not slugs:
        return set()
    keys = [f"{MACHINERY_TRICKLE_COOLDOWN_PREFIX}{slug}" for slug in slugs]
    vals = _redis_mget_safe(rc, keys)
    if vals is not None:
        return {
            slug
            for slug, val in zip(slugs, vals)
            if isinstance(val, (bytes, bytearray, str, int, float)) and bool(val)
        }
    if not callable(getattr(type(rc), "get", None)):
        return set()
    cooled: set[str] = set()
    for slug, key in zip(slugs, keys):
        try:
            raw = rc.get(key)
        except Exception:
            logger.debug("machinery trickle cooldown read failed for %s", slug, exc_info=True)
            continue
        if isinstance(raw, (bytes, bytearray, str, int, float)) and bool(raw):
            cooled.add(slug)
    return cooled


def _record_machinery_trickle_cooldowns(rc: Any, slugs_outcomes: Any) -> list[str]:
    """Cool down slugs that timed out in the 30s trickle so the queue never jams (#13445)."""
    if rc is None or not isinstance(slugs_outcomes, dict):
        return []
    timed_out = sorted(
        slug
        for slug, info in slugs_outcomes.items()
        if isinstance(info, dict) and info.get("outcome") == "timeout"
    )
    if not timed_out:
        return []
    if not callable(getattr(rc, "setex", None)):
        return []
    entries = [
        (f"{MACHINERY_TRICKLE_COOLDOWN_PREFIX}{slug}", MACHINERY_TRICKLE_COOLDOWN_TTL_S, "1")
        for slug in timed_out
    ]
    try:
        _redis_setex_batch(rc, entries)
    except Exception:
        logger.debug("machinery trickle cooldown write failed for %s", timed_out, exc_info=True)
        return []
    return timed_out


async def _prewarm_live_machinery_roundups(
    rc, *, deadline_s: float = 20.0, skip_trickle: bool | None = None
) -> dict:
    """Republish live (60s TTL) and absent machinery groupings on the 30s realtime rail.

    - Live machinery groupings (or slates with a game starting within 3 minutes)
      are rebuilt FIRST so a 60s live entry always outlasts the 30s wait for the
      next refresh (~29s headroom) and never disappears from Discover during games.
    - Missing/expired keys rebuild SECOND; still-valid-stale non-live keys due at
      >= 70% soft TTL trickle at most 2 oldest slugs per 30s pass (#13445) when
      Discover is NOT among the live shapes and cooled-down timeout slugs sit out
      next passes so non-live groupings never starve 5-shape live passes or jam.
    - Returns immediately with zero Redis/DB calls when the machinery switch is off.
    """
    import time as _time

    from app.routes.containers import containers_read_enabled
    from app.utils.container_machinery import container_machinery_enabled
    from app.utils.roundup_containers import (
        ROUNDUP_PRODUCERS,
        _is_machinery_producer_slug,
        ensure_optional_roundup_candidates,
    )

    if not container_machinery_enabled() or not containers_read_enabled():
        return {"outcome": "disabled", "warmed": 0}

    effective_skip_trickle = (
        _PREWARM_MACHINERY_SKIP_TRICKLE_VAR.get()
        if skip_trickle is None
        else bool(skip_trickle)
    )
    ensure_optional_roundup_candidates()
    registered = sorted(
        p.slug
        for p in ROUNDUP_PRODUCERS.values()
        if _is_machinery_producer_slug(p.slug)
        and (p.enabled is None or p.enabled())
        and getattr(p, "stage", "public") == "public"
    )
    registered_set = set(registered)
    live_slugs = sorted(s for s in _live_machinery_slugs(rc) if s in registered_set)
    missing_or_expired, proactive_due = _partition_absent_machinery_slugs(
        rc, registered_slugs=registered, exclude=set(live_slugs)
    )
    if effective_skip_trickle:
        cooled_down_slugs: list[str] = []
        due_batch: list[str] = []
    else:
        cooled_down_set = _machinery_trickle_cooled_down_slugs(rc, proactive_due)
        cooled_down_slugs = [s for s in proactive_due if s in cooled_down_set]
        due_batch = [s for s in proactive_due if s not in cooled_down_set][:2]
    absent_slugs = [*missing_or_expired, *due_batch]
    if not live_slugs and not absent_slugs:
        return {
            "outcome": "idle",
            "warmed": 0,
            "live_slugs": [],
            "absent_slugs": [],
            "trickle_skipped_discover_live": effective_skip_trickle,
            "trickle_cooled_down": cooled_down_slugs,
            "trickle_cooldown_recorded": [],
            "slugs": {},
        }

    started = _time.monotonic()
    combined_slugs: dict[str, dict] = {}
    warmed = 0

    async def _run_batch(conc: int, budget_s: float, slugs_batch: list[str]) -> dict:
        tok = _PREWARM_MACHINERY_CONCURRENCY_VAR.set(conc)
        wall_tok = _PREWARM_MACHINERY_WALL_BUDGET_VAR.set(True)
        try:
            return await _prewarm_machinery_roundups(deadline_s=budget_s, slugs=slugs_batch)
        finally:
            _PREWARM_MACHINERY_WALL_BUDGET_VAR.reset(wall_tok)
            _PREWARM_MACHINERY_CONCURRENCY_VAR.reset(tok)

    if live_slugs and deadline_s >= 1.0:
        res_live = await _run_batch(2, deadline_s, live_slugs)
        combined_slugs.update(res_live.get("slugs") or {})
        warmed += int(res_live.get("warmed") or 0)

    remaining_s = deadline_s - (_time.monotonic() - started)
    if missing_or_expired and remaining_s >= 1.5:
        res_missing = await _run_batch(2, min(remaining_s, 6.0), missing_or_expired)
        combined_slugs.update(res_missing.get("slugs") or {})
        warmed += int(res_missing.get("warmed") or 0)

    cooldown_recorded: list[str] = []
    remaining_s = deadline_s - (_time.monotonic() - started)
    if due_batch and remaining_s >= 1.5:
        res_due = await _run_batch(1, min(remaining_s, 4.0), due_batch)
        due_slugs_res = res_due.get("slugs") or {}
        combined_slugs.update(due_slugs_res)
        warmed += int(res_due.get("warmed") or 0)
        cooldown_recorded = _record_machinery_trickle_cooldowns(rc, due_slugs_res)
        if cooldown_recorded:
            logger.info(
                "Machinery trickle cooldown armed for %s (%ds) after timeout (#13445)",
                cooldown_recorded,
                MACHINERY_TRICKLE_COOLDOWN_TTL_S,
            )

    return {
        "outcome": "ok" if warmed else "empty",
        "warmed": warmed,
        "live_slugs": live_slugs,
        "absent_slugs": absent_slugs,
        "trickle_skipped_discover_live": effective_skip_trickle,
        "trickle_cooled_down": cooled_down_slugs,
        "trickle_cooldown_recorded": cooldown_recorded,
        "wall_ms": round((_time.monotonic() - started) * 1000.0, 1),
        "total_db_ms": round(
            sum(float(v.get("elapsed_ms") or 0.0) for v in combined_slugs.values()), 1
        ),
        "slugs": combined_slugs,
    }


def _active_standing_retired_slugs(rc: Any, now_ts: float) -> set[str]:
    """Return fixed-member standing slugs whose settled-retired marker is still active (#13718)."""
    from app.utils.roundup_containers import (
        STANDING_RETIRED_SLUGS_KEY,
        STANDING_RETIRED_SLUGS_TTL_S,
    )

    if rc is None or not hasattr(rc, "hgetall"):
        return set()
    try:
        raw_retired = rc.hgetall(STANDING_RETIRED_SLUGS_KEY) or {}
    except Exception:
        return set()
    retired_decoded = _decode_redis_key_hash(raw_retired)
    active: set[str] = set()
    for slug, ts_val in retired_decoded.items():
        if ts_val is None or 0.0 <= (now_ts - float(ts_val)) < STANDING_RETIRED_SLUGS_TTL_S:
            active.add(slug)
    return active


async def _prewarm_standing_roundups(
    deadline_s: float = 15.0,
    *,
    slugs: list[str] | set[str] | tuple[str, ...] | None = None,
    rc: object | None = None,
    use_wall_budget: bool | None = None,
) -> dict:
    """Warm cacheable standing round-ups into shared Redis (#12529).

    Excludes uncacheable producers (``rule.cache == 'none'`` or ``yardstick_pair``)
    so live comparisons still re-compute per request while the remaining ~20
    standing producers resolve via Redis MGET with zero Discover drop-offs.
    """
    import asyncio
    import time as _time
    from collections.abc import Mapping

    from app.routes.containers import containers_read_enabled
    from app.tasks.base import get_task_session
    from app.utils.roundup_containers import (
        ROUNDUP_PRODUCERS,
        ROUNDUP_STANDING_PREWARM_FRESH_TTL_S,
        STANDING_WARM_SLUGS_KEY,
        STANDING_WARM_SLUGS_TTL_S,
        _is_machinery_producer_slug,
        _roundup_payload_has_live_event,
        evaluate_roundup_producer,
        store_roundup_cache_sync,
        store_roundup_nothing_to_show_sync,
        store_roundup_settled_retired_sync,
        verify_roundup_cache_sync,
    )

    if not containers_read_enabled():
        return {"outcome": "disabled", "warmed": 0}

    sync_rc = rc
    if sync_rc is None:
        try:
            from app.tasks.redis_state import get_redis_client

            sync_rc = get_redis_client()
        except Exception:  # noqa: BLE001 — test environments without Redis
            sync_rc = None

    slug_filter = set(slugs) if slugs is not None else None
    now_ts = _time.time()
    retired_slugs = _active_standing_retired_slugs(sync_rc, now_ts) if slug_filter is None else set()

    def _is_cacheable_standing(prod) -> bool:
        if _is_machinery_producer_slug(prod.slug):
            return False
        if prod.enabled is not None and not prod.enabled():
            return False
        if (prod.valid_from is not None and now_ts < prod.valid_from) or (
            prod.valid_until is not None and now_ts >= prod.valid_until
        ):
            return False
        rule_cfg = prod.rule if isinstance(prod.rule, Mapping) else {}
        if rule_cfg.get("cache") == "none" or rule_cfg.get("producer") == "yardstick_pair":
            return False
        return slug_filter is None or prod.slug in slug_filter

    all_standing = [p for p in ROUNDUP_PRODUCERS.values() if _is_cacheable_standing(p)]
    skipped_retired = [p for p in all_standing if p.slug in retired_slugs]
    producers = [p for p in all_standing if p.slug not in retired_slugs]
    retired_results = {
        p.slug: {
            "outcome": "settled_retired",
            "reason": "all_members_settled",
            "elapsed_ms": 0.0,
            "live": False,
            "redis_written": False,
            "redis_read_back": False,
            "redis_ttl_s": None,
        }
        for p in skipped_retired
    }
    if not producers:
        return {"outcome": "empty", "warmed": 0, "slugs": retired_results}

    effective_wall_budget = (
        _PREWARM_STANDING_WALL_BUDGET_VAR.get()
        if use_wall_budget is None
        else bool(use_wall_budget)
    )
    wall_started = _time.monotonic()
    db_sem = asyncio.Semaphore(3)

    async def _warm_one(prod) -> tuple[str, dict]:
        t0 = _time.monotonic()
        effective_deadline_s = deadline_s
        try:
            async with db_sem:
                if effective_wall_budget:
                    effective_deadline_s = deadline_s - (_time.monotonic() - wall_started)
                    if effective_deadline_s < 0.75:
                        return prod.slug, {
                            "outcome": "skipped_no_time",
                            "elapsed_ms": 0.0,
                            "live": False,
                            "redis_written": False,
                            "redis_read_back": False,
                            "redis_ttl_s": None,
                        }
                async with get_task_session(
                    statement_timeout_ms=max(1000, int(effective_deadline_s * 1000))
                ) as db:
                    import inspect as _inspect

                    eval_meta: dict[str, Any] = {}
                    eval_kwargs: dict[str, Any] = {"force_refresh": True}
                    if (
                        "outcome_meta"
                        in _inspect.signature(evaluate_roundup_producer).parameters
                    ):
                        eval_kwargs["outcome_meta"] = eval_meta
                    fi, cp = await asyncio.wait_for(
                        evaluate_roundup_producer(prod, db, **eval_kwargs),
                        timeout=effective_deadline_s,
                    )
                    elapsed_ms = round((_time.monotonic() - t0) * 1000.0, 1)
                    ok = fi is not None and cp is not None
                    redis_written = False
                    redis_read_back = False
                    redis_ttl_s = None
                    outcome_label = "ok" if ok else "refused"
                    if ok and sync_rc is not None:
                        redis_written = store_roundup_cache_sync(
                            sync_rc,
                            prod.slug,
                            _time.time(),
                            fi,
                            cp,
                            prewarm_fresh_ttl_s=ROUNDUP_STANDING_PREWARM_FRESH_TTL_S,
                        )
                        if redis_written:
                            redis_read_back, redis_ttl_s = verify_roundup_cache_sync(
                                sync_rc, prod.slug
                            )
                            if hasattr(sync_rc, "hset"):
                                try:
                                    sync_rc.hset(
                                        STANDING_WARM_SLUGS_KEY, prod.slug, "1"
                                    )
                                    if hasattr(sync_rc, "expire"):
                                        sync_rc.expire(
                                            STANDING_WARM_SLUGS_KEY,
                                            STANDING_WARM_SLUGS_TTL_S,
                                        )
                                except Exception:
                                    pass
                    elif not ok and cp is not None and eval_meta.get("settled_retired") is True:
                        outcome_label = "settled_retired"
                        if sync_rc is not None:
                            redis_written = store_roundup_settled_retired_sync(
                                sync_rc,
                                prod.slug,
                                _time.time(),
                                cp,
                                reason=eval_meta.get("reason") or "all_members_settled",
                                fixed_members=bool(eval_meta.get("fixed_members")),
                                long_skip=bool(eval_meta.get("long_skip")),
                            )
                    elif not ok and eval_meta.get("clean_empty") is True:
                        outcome_label = "nothing_to_show"
                        if sync_rc is not None:
                            redis_written = store_roundup_nothing_to_show_sync(
                                sync_rc,
                                prod.slug,
                                _time.time(),
                                reason=eval_meta.get("reason"),
                            )
                            if redis_written and hasattr(sync_rc, "hset"):
                                try:
                                    sync_rc.hset(
                                        STANDING_WARM_SLUGS_KEY, prod.slug, "1"
                                    )
                                    if hasattr(sync_rc, "expire"):
                                        sync_rc.expire(
                                            STANDING_WARM_SLUGS_KEY,
                                            STANDING_WARM_SLUGS_TTL_S,
                                        )
                                except Exception:
                                    pass
                    return prod.slug, {
                        "outcome": outcome_label,
                        "reason": eval_meta.get("reason"),
                        "elapsed_ms": elapsed_ms,
                        "live": bool(_roundup_payload_has_live_event(cp)) if ok else False,
                        "redis_written": redis_written,
                        "redis_read_back": redis_read_back,
                        "redis_ttl_s": redis_ttl_s,
                    }
        except asyncio.TimeoutError:
            elapsed_ms = round((_time.monotonic() - t0) * 1000.0, 1)
            logger.warning(
                "Standing roundup pre-warm timeout for %s after %.1fs",
                prod.slug,
                effective_deadline_s,
            )
            return prod.slug, {
                "outcome": "timeout",
                "elapsed_ms": elapsed_ms,
                "live": False,
                "redis_written": False,
                "redis_read_back": False,
                "redis_ttl_s": None,
            }
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = round((_time.monotonic() - t0) * 1000.0, 1)
            logger.warning("Standing roundup pre-warm failed for %s: %s", prod.slug, exc)
            return prod.slug, {
                "outcome": "error",
                "elapsed_ms": elapsed_ms,
                "live": False,
                "redis_written": False,
                "redis_read_back": False,
                "redis_ttl_s": None,
            }

    pairs = await asyncio.gather(*(_warm_one(p) for p in producers))
    results = {**retired_results, **dict(pairs)}
    wall_ms = round((_time.monotonic() - wall_started) * 1000.0, 1)
    total_db_ms = round(sum(float(v.get("elapsed_ms") or 0.0) for v in results.values()), 1)
    warmed = sum(1 for v in results.values() if v.get("outcome") == "ok")
    return {
        "outcome": "ok" if warmed else "empty",
        "warmed": warmed,
        "wall_ms": wall_ms,
        "total_db_ms": total_db_ms,
        "slugs": results,
    }


async def _prewarm_live_standing_roundups(rc, *, deadline_s: float = 15.0) -> dict:
    """Refresh live or armed-absent standing round-ups on the 30s realtime rail (#12529).

    Fails closed (returns `idle` with zero `exists` / DB calls) until either
    `STANDING_LIVE_SLUGS_KEY` or `STANDING_WARM_SLUGS_KEY` has been populated.
    """
    import time as _time
    from collections.abc import Mapping

    from app.routes.containers import containers_read_enabled
    from app.utils.roundup_containers import (
        ROUNDUP_PRODUCERS,
        STANDING_LIVE_SLUGS_KEY,
        STANDING_WARM_SLUGS_KEY,
        _is_machinery_producer_slug,
        _redis_cache_key,
    )

    if not containers_read_enabled():
        return {"outcome": "disabled", "warmed": 0}

    try:
        raw_live = rc.hgetall(STANDING_LIVE_SLUGS_KEY) or {}
        raw_warm = rc.hgetall(STANDING_WARM_SLUGS_KEY) or {}
    except Exception:
        return {"outcome": "idle", "warmed": 0}

    live_decoded = _decode_redis_key_hash(raw_live)
    warm_decoded = _decode_redis_key_hash(raw_warm)
    if not live_decoded and not warm_decoded:
        return {"outcome": "idle", "warmed": 0}

    now_ts = _time.time()
    retired_slugs = _active_standing_retired_slugs(rc, now_ts)
    registered_set = {
        p.slug
        for p in ROUNDUP_PRODUCERS.values()
        if not _is_machinery_producer_slug(p.slug)
        and p.slug not in retired_slugs
        and (p.enabled is None or p.enabled())
        and (p.valid_from is None or now_ts >= p.valid_from)
        and (p.valid_until is None or now_ts < p.valid_until)
        and (
            (p.rule if isinstance(p.rule, Mapping) else {}).get("cache") != "none"
            and (p.rule if isinstance(p.rule, Mapping) else {}).get("producer")
            != "yardstick_pair"
        )
    }
    live_slugs = sorted(s for s in live_decoded if s in registered_set)
    eligible_warm = sorted(
        s for s in warm_decoded if s in registered_set and s not in live_slugs
    )
    warm_key_by_slug = {slug: _redis_cache_key(slug) for slug in eligible_warm}
    exists_map = _redis_exists_batch(rc, list(warm_key_by_slug.values()))
    absent_slugs = [
        slug for slug in eligible_warm if exists_map.get(warm_key_by_slug[slug]) is False
    ]

    if not live_slugs and not absent_slugs:
        return {"outcome": "idle", "warmed": 0, "live_slugs": [], "absent_slugs": []}

    started = _time.monotonic()
    combined_slugs: dict[str, dict] = {}
    warmed = 0
    wall_tok = _PREWARM_STANDING_WALL_BUDGET_VAR.set(True)
    try:
        if live_slugs and deadline_s >= 1.0:
            res_live = await _prewarm_standing_roundups(
                deadline_s=deadline_s, slugs=live_slugs, rc=rc
            )
            combined_slugs.update(res_live.get("slugs") or {})
            warmed += int(res_live.get("warmed") or 0)
        remaining_s = deadline_s - (_time.monotonic() - started)
        if absent_slugs and remaining_s >= 1.5:
            res_absent = await _prewarm_standing_roundups(
                deadline_s=remaining_s, slugs=absent_slugs, rc=rc
            )
            combined_slugs.update(res_absent.get("slugs") or {})
            warmed += int(res_absent.get("warmed") or 0)
    finally:
        _PREWARM_STANDING_WALL_BUDGET_VAR.reset(wall_tok)

    return {
        "outcome": "ok" if warmed else "empty",
        "warmed": warmed,
        "live_slugs": live_slugs,
        "absent_slugs": absent_slugs,
        "slugs": combined_slugs,
    }


async def _prewarm_live_feed_shapes(report_out: dict[str, Any] | None = None):
    """Republish live shapes (#2236) and rebuild any shape that has GONE (LAT-P112).

    The narrow half of the warm rail. Where `_prewarm_discover_feed_responses`
    warms every first-paint shape every 120s, this fires every
    `FEED_LIVE_REPUBLISH_PERIOD_S` over ONLY the shapes the last warm observed to
    be live — because those are the only ones whose cache entry dies at 60s and
    therefore the only ones the 120s pass structurally cannot keep warm.

    LAT-P112 ADDS A SECOND, SMALLER SELECTION, AND IT IS A SAFETY NET RATHER
    THAN A SECOND WARM RAIL. `#2236` proved its invariant against the host
    beat's DECLARED 120s period. Production does not deliver 120s: that beat is
    routed to the `background` queue (depth 25 while `realtime` was 0) and its
    last 49 fires had a p50 gap of 138s and a maximum of 2,511s, with ten gaps
    past the 300s non-live stale ceiling. Past that ceiling the entry is not
    stale, it is gone, and the next arrival pays a full cold build — 3,722.7 ms
    in production's own always-sampled `/api/feed` window, against a 10.8 ms hit
    p50. This pass is on `realtime`, held its declared 40s p50 across the same
    24 hours, and is therefore the only rail in the system that can be relied on
    to notice. So it now also rebuilds any first-paint shape whose stale mirror
    has disappeared (`_absent_prewarm_labels`).

    THE NET NEVER COMPETES WITH THE INVARIANT. Live labels are ordered FIRST and
    take their budget slices first; absent labels get what is left. #2236's
    ceiling is load-bearing and a safety net must not be able to push a live
    republish past it. Nothing about `FEED_LIVE_REPUBLISH_PERIOD_S` or
    `FEED_LIVE_REPUBLISH_BUDGET_S` changes here, so
    `live_republish_headroom_s()` is untouched.

    OUT OF SCOPE, NAMED: `GROUPED_FEED_PREWARM_SHAPES`. Those two shapes have
    the same exposure, but `/api/futures/grouped-feed` is the Sports tab's THIRD
    request and does not gate first paint (`cold_path_snapshot.py` marks it
    `blocking=False`). Widening the net to a non-blocking route would buy slot
    time on the realtime queue for a wait nobody is doing.

    Three properties, each of which is the reason a line of this is shaped the
    way it is:

    * **It usually does nothing.** Off-hours the live set is empty and the pass
      is one `HGETALL` — this is what makes a sub-minute beat affordable next to a
      120s pass that costs p50 9.8s. The cost scales with the number of shapes
      that are actually live, which is the only thing it should scale with.
      LAT-P112 keeps that true: when the host rail is healthy every mirror
      exists, so the net's whole cost is one `HGETALL` plus five `EXISTS` and it
      builds nothing. It scales with the number of shapes that are actually
      GONE, which is likewise the only thing it should scale with.
    * **It builds through the same function as the main pass.**
      `_prewarm_feed_shape` resolves the key by scope readback, applies the live
      ceiling, refuses degraded and empty payloads, and records liveness. A
      second, faster republisher that reimplemented any of that would be the
      LAT-P001 two-writers defect with a new period attached.
    * **#3233: it builds its targets CONCURRENTLY, up to
      `FEED_LIVE_REPUBLISH_CONCURRENCY` at a time, and skips a target it cannot
      finish.** It used to run them serially, each given `BUDGET / N` — a slice
      that fell under the cost of one build the moment N reached 5, at which
      point the pass killed every target it started and published nothing while
      reporting `failures_24h: 0`. The wall could not be widened — it is the
      BUDGET term of the #2216 ceiling, and since LAT-P182 (#3827) every second added to
      it comes out of `FEED_LIVE_REPUBLISH_MIN_HEADROOM_S` — so the fix is waves
      rather than slices, checked by `live_republish_target_headroom_s()`.
    * **A shape that stops being live leaves on its own.** The warm it just ran
      rewrites the live set, so the set converges within one pass in both
      directions and no separate expiry logic exists to get wrong.

    COST, stated rather than left to be discovered. Restated at LAT-P182 (#3827)'s 30s
    period (was 40s); the pass runs on `realtime`, not `background`:
      * Idle (the overnight case): one `HGETALL` + one `SETEX`, ~2,880 passes/day
        (was ~2,160), well under two minutes of slot time across the whole day.
      * Live, taking 8h/day with two live shapes as the working figure: ~960
        passes x 2 builds x ~1.2s ~= 38 min/day (was ~29).
      * The lane it is spent on was MEASURED and not assumed: LAT-P179 sampled
        `realtime` on 22 consecutive ticks and found queue depth 0 and 3 of the 4
        slots free on every one.
      * Worst case for a SINGLE pass — 20s budget, 28s hard limit — is strictly
        smaller than the pass it sits beside, which may hold a slot for 80s of
        budget under a 120s soft limit.

    NOT DONE, and named so it is a decision rather than an oversight: the build
    itself is not made faster. #3233's own measurement shows a tail past 11 s
    (the 120 s host pass times out on `discover` at its 11.4 s slice), and two
    waves of an 11 s build is 22 s, which does not fit a 20 s wall either. The
    concurrency change covers the common case completely and turns the tail case
    from "0 of 5 published" into "3 of 5"; it does not claim to make the tail
    fit. That needs the feed build to get cheaper and is a different ship.

    ALSO NOT DONE, and LAT-P182 (#3827) CHANGED THE REASON RATHER THAN THE DECISION —
    the old text is corrected here rather than quietly edited, because a reader
    who re-derives it from the new numbers will get a different answer than the
    one on the page. This still does not skip a shape whose current publication
    would survive to the next pass. Under 40 + 20 == 60 the old text was right
    that such a skip could NEVER fire; the previous sentence of that paragraph
    then predicted, correctly, that shortening the period would make it real.

    It is real now, and it is still not worth it. The skip is safe only when the
    remaining TTL exceeds `PERIOD + BUDGET` (50s) — skipping on anything less
    reopens exactly the hole this pass exists to close — and in steady state the
    entry this pass finds is one period old, so its TTL is ~30s and the skip does
    not fire. It fires only when the entry was published within the last
    `FEED_LIVE_REPUBLISH_MIN_HEADROOM_S` seconds, i.e. only on coincidence with
    the 120s host pass: a ~10s window in every 120s, so under a tenth of host
    passes. Buying that with one Redis `TTL` round trip per shape on every one of
    ~2,880 daily passes is the wrong trade, and it would be the wrong trade
    silently — the reads happen whether or not the skip ever fires.

    Never raises; the caller wraps it too.
    """
    import asyncio
    import time as _time
    from datetime import datetime, timezone

    from app.tasks.redis_state import get_redis_client
    from app.utils.feed_cache import (
        FEED_LIVE_REPUBLISH_BUDGET_S,
        FEED_LIVE_REPUBLISH_CONCURRENCY,
        FEED_LIVE_REPUBLISH_PERIOD_S,
        FEED_PREWARM_MIN_VIABLE_BUILD_S,
    )

    rc = get_redis_client()
    pass_started = _time.monotonic()

    for switch, name in (
        (FEED_PREWARM_ENABLED_KEY, "the warm rail"),
        (FEED_LIVE_PREWARM_ENABLED_KEY, "the live republish"),
    ):
        try:
            raw_enabled = rc.get(switch)
        except Exception:
            logger.debug("live pre-warm kill-switch read failed", exc_info=True)
            continue
        if raw_enabled is None:
            continue
        value = (
            raw_enabled.decode()
            if isinstance(raw_enabled, (bytes, bytearray))
            else raw_enabled
        )
        if str(value).strip() == "0":
            logger.info("Live feed republish skipped — %s kill switch is off", name)
            return "disabled"

    live_labels = _live_prewarm_labels(rc)
    # LAT-P112: live first, absent second — see the docstring. The budget is
    # allocated in list order, so this ordering IS the priority rule and not a
    # cosmetic one.
    absent_labels = _absent_prewarm_labels(rc, exclude=live_labels)
    if absent_labels:
        logger.warning(
            "Feed warm HOLE detected — %s had no stale mirror; rebuilding on the "
            "%ss republish rail (LAT-P112). The 120s host beat is late or starved.",
            sorted(absent_labels),
            FEED_LIVE_REPUBLISH_PERIOD_S,
        )
    targets = [(s["label"], s) for s in FEED_PREWARM_SHAPES if s["label"] in live_labels]
    targets += [
        (s["label"], s) for s in FEED_PREWARM_SHAPES if s["label"] in absent_labels
    ]
    targets, derived_children_by_parent = _group_live_prewarm_targets(
        targets, live_labels=live_labels, absent_labels=absent_labels
    )

    # #3233: the targets build CONCURRENTLY under one wall, not serially under
    # 1/N slices of it.
    #
    # The slices were the defect. `_prewarm_target_deadline` guarantees every
    # target at least `BUDGET / N`, which is arithmetically true and, once N
    # reached 5, put the floor at 4 s — under the cost of one feed build. So
    # every target was started and killed: 20.1 s burned on every one of 1,322
    # daily passes, 290 `Feed pre-warm TIMEOUT`s in 24 h, nothing published, and
    # `failures_24h: 0` throughout because a timeout is a returned outcome.
    # Dividing a wall below the cost of one item does not make the pass do less,
    # it makes it do NOTHING — see `live_republish_target_headroom_s()`.
    #
    # Why concurrency and not a bigger wall: the budget is a term of the #2216
    # ceiling (`live_republish_headroom_s()`), and since LAT-P182 (#3827) the slack beside
    # it is a NAMED reserve for this beat's own lateness
    # (`FEED_LIVE_REPUBLISH_MIN_HEADROOM_S`), not spare wall. So the budget is
    # still not available to be raised. The semaphore is the only term left.
    #
    # THE ORDERING RULE SURVIVES, and it survives by construction rather than by
    # care. `gather` creates the tasks in list order and `asyncio.Semaphore`
    # hands the lock to its waiters FIFO, so live labels acquire before absent
    # ones exactly as the serial loop ran them — LAT-P112's "the net never
    # competes with the invariant" is preserved.
    #
    # A TARGET THAT CANNOT FINISH IS NOT STARTED. A build killed at its deadline
    # costs the same database work as one that completes and publishes nothing,
    # so a target holding less than `FEED_PREWARM_MIN_VIABLE_BUILD_S` of wall is
    # skipped and says so. That is the difference between spending the tail of a
    # budget and burning it.
    semaphore = asyncio.Semaphore(FEED_LIVE_REPUBLISH_CONCURRENCY)
    shapes: dict[str, dict] = {}

    async def _republish(label: str, shape: dict) -> None:
        async with semaphore:
            remaining_s = FEED_LIVE_REPUBLISH_BUDGET_S - (
                _time.monotonic() - pass_started
            )
            if remaining_s < FEED_PREWARM_MIN_VIABLE_BUILD_S:
                logger.warning(
                    "Feed republish SKIPPED %s — %.1fs of wall left, under the %.1fs "
                    "a build costs; starting it would spend the work and publish "
                    "nothing (#3233)",
                    label,
                    remaining_s,
                    FEED_PREWARM_MIN_VIABLE_BUILD_S,
                )
                shapes[label] = {
                    "outcome": "skipped_no_time",
                    "remaining_s": round(remaining_s, 1),
                }
                return
            # The deadline is what is LEFT of the wall, not a slice of it. The
            # pass still cannot overrun `BUDGET`, because every target's timeout
            # is measured from the same start.
            derived_children = derived_children_by_parent.get(label) or []
            derived_out: dict[str, dict[str, Any]] = {}
            derived_token = (
                _PREWARM_DERIVED_SIBLINGS_VAR.set((derived_children, derived_out))
                if derived_children
                else None
            )
            try:
                shapes[label] = await _prewarm_feed_shape(
                    dict(shape), rc, deadline_s=remaining_s
                )
            finally:
                if derived_token is not None:
                    _PREWARM_DERIVED_SIBLINGS_VAR.reset(derived_token)
            for child_shape in derived_children:
                child_label = child_shape["label"]
                if child_label in derived_out:
                    shapes[child_label] = derived_out[child_label]
                    continue
                child_remaining_s = FEED_LIVE_REPUBLISH_BUDGET_S - (
                    _time.monotonic() - pass_started
                )
                if child_remaining_s < FEED_PREWARM_MIN_VIABLE_BUILD_S:
                    shapes[child_label] = {
                        "outcome": "skipped_no_time",
                        "remaining_s": round(child_remaining_s, 1),
                    }
                else:
                    shapes[child_label] = await _prewarm_feed_shape(
                        dict(child_shape), rc, deadline_s=child_remaining_s
                    )

    # #12288: run live/due machinery roundup prewarm CONCURRENTLY with the feed
    # shapes inside the same bounded pass budget so slow discover builds (~19s
    # out of 20s) never starve machinery refreshes to <1.5s. Zero Redis/DB work
    # when machinery is switched off, and <2ms idle when all 5 keys are fresh.
    machinery_live_result: dict = {"outcome": "disabled", "warmed": 0}
    standing_live_result: dict = {"outcome": "idle", "warmed": 0}
    pending_mach_bases: dict[str, dict] = {}

    discover_live = bool(live_labels & {"discover", "discover_native"})

    async def _run_machinery_live() -> None:
        nonlocal machinery_live_result, standing_live_result
        remaining_s = max(
            0.0, float(FEED_LIVE_REPUBLISH_BUDGET_S) - (_time.monotonic() - pass_started)
        )
        if remaining_s < 1.0:
            return
        skip_tok = _PREWARM_MACHINERY_SKIP_TRICKLE_VAR.set(discover_live)
        try:
            machinery_live_result, standing_live_result = await asyncio.gather(
                _prewarm_live_machinery_roundups(
                    rc, deadline_s=min(18.0, remaining_s)
                ),
                _prewarm_live_standing_roundups(
                    rc, deadline_s=min(14.0, remaining_s)
                ),
            )
        finally:
            _PREWARM_MACHINERY_SKIP_TRICKLE_VAR.reset(skip_tok)

    mach_snap_cache: dict[Any, Any] = {}
    pending_token = _PREWARM_PENDING_MACH_BASES_VAR.set(pending_mach_bases)
    snap_token = _PREWARM_MACHINERY_SNAPSHOT_CACHE_VAR.set(mach_snap_cache)
    pass_wall_cap_s = float(FEED_LIVE_REPUBLISH_BUDGET_S) + _LIVE_PREWARM_PASS_WALL_GRACE_S
    outer_timeout_s = max(1.0, pass_wall_cap_s - (_time.monotonic() - pass_started))
    pass_wall_capped = False
    try:
        from app.routes.title_feed_projection import warm_registered_futures_projections

        gather_fut = asyncio.gather(
            *(_republish(label, shape) for label, shape in targets),
            _run_machinery_live(),
            warm_registered_futures_projections(rc, 5.0),
        )
        try:
            await asyncio.wait_for(gather_fut, timeout=outer_timeout_s)
        except asyncio.TimeoutError:
            pass_wall_capped = True
            logger.warning(
                "Feed live pre-warm hit outer wall cap after %.1fs (budget=%ss) — "
                "returning partial report instead of SoftTimeLimitExceeded (#14183)",
                _time.monotonic() - pass_started,
                FEED_LIVE_REPUBLISH_BUDGET_S,
            )
            for target_label, _shape in targets:
                if target_label not in shapes:
                    shapes[target_label] = {
                        "outcome": "timeout",
                        "reason": "pass_wall_cap",
                    }
                for child_shape in derived_children_by_parent.get(target_label) or []:
                    child_label = child_shape["label"]
                    if child_label not in shapes:
                        shapes[child_label] = {
                            "outcome": "timeout",
                            "reason": "pass_wall_cap",
                        }
    finally:
        _PREWARM_PENDING_MACH_BASES_VAR.reset(pending_token)

    # #12529: If a Discover build finished ahead of `_prewarm_live_machinery_roundups`
    # with `incomplete`, OR carried live machinery groupings whose cache was then
    # refreshed during `gather`, re-run the pure-Python `<5 ms` splice now so
    # `:machinery` receives the fresh live timestamp/TTL.
    _mach_warmed_n = int(machinery_live_result.get("warmed") or 0)
    if _mach_warmed_n > 0:
        mach_snap_cache.clear()
    try:
        if not pass_wall_capped and (pass_wall_cap_s - (_time.monotonic() - pass_started)) >= 0.5:
            for pending_label, pending_entry in pending_mach_bases.items():
                if not isinstance(pending_entry, dict) or "mach_base" not in pending_entry:
                    continue
                if not pending_entry.get("force_retry") and _mach_warmed_n <= 0:
                    continue
                try:
                    _retry_pub_kwargs: dict[str, Any] = {}
                    _retry_killed = pending_entry.get("killed_slugs")
                    if _retry_killed is not None:
                        _retry_pub_kwargs["killed_slugs"] = _retry_killed
                    _retry_killed_members = pending_entry.get("killed_member_sets")
                    if _retry_killed_members is not None:
                        _retry_pub_kwargs["killed_member_sets"] = _retry_killed_members
                    retry_res = _publish_machinery_feed_from_prewarm_base(
                        rc,
                        mach_base=pending_entry["mach_base"],
                        label=pending_label,
                        **_retry_pub_kwargs,
                    )
                    if isinstance(retry_res, dict) and retry_res.get("outcome") == "ok":
                        if retry_res.get("page_base_key"):
                            _record_shape_key_in_hash(
                                rc,
                                FEED_PREWARM_MACHINERY_KEYS_KEY,
                                pending_label,
                                str(retry_res["page_base_key"]),
                            )
                        if retry_res.get("live"):
                            _record_shape_liveness(rc, pending_label, True)
                except Exception:
                    logger.debug(
                        "Post-gather machinery splice retry failed for %s",
                        pending_label,
                        exc_info=True,
                    )
    finally:
        _PREWARM_MACHINERY_SNAPSHOT_CACHE_VAR.reset(snap_token)

    # The idle pass reports too, and that is deliberate (gotcha #53). "Nothing was
    # live" and "this beat has not run since the deploy" are different facts with
    # opposite remedies, and an absent status key states both. One `setex` per
    # pass is not a cost worth buying that ambiguity with.
    report = {
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "period_s": FEED_LIVE_REPUBLISH_PERIOD_S,
        "live_labels": sorted(live_labels),
        # LAT-P112: reported separately from `live_labels`, never merged into
        # it. A reader must be able to ask "did the host rail leave a hole, and
        # which shape" without inferring it — an empty list here every pass is
        # the healthy state, and a non-empty one is a `background`-queue
        # incident this pass covered for rather than a liveness fact.
        "absent_labels": sorted(absent_labels),
        "shapes": shapes,
        "pass_budget_s": FEED_LIVE_REPUBLISH_BUDGET_S,
        # #3233: report the concurrency the wall was actually spent at. Without
        # it a reader cannot tell a pass that served five targets in two waves
        # from one that served five serially and killed three — the two produce
        # the same `pass_budget_s` and, before this change, the same duration.
        "concurrency": FEED_LIVE_REPUBLISH_CONCURRENCY,
        "budget_left_s": round(
            max(
                0.0,
                FEED_LIVE_REPUBLISH_BUDGET_S - (_time.monotonic() - pass_started),
            ),
            1,
        ),
    }
    if machinery_live_result.get("outcome") != "disabled":
        report["machinery"] = machinery_live_result
    if standing_live_result.get("outcome") not in {"disabled", "idle"}:
        report["standing"] = standing_live_result
    if pass_wall_capped:
        report["pass_wall_capped"] = True
    if report_out is not None:
        report_out.update(report)
    try:
        rc.setex(
            FEED_LIVE_PREWARM_STATUS_KEY,
            FEED_PREWARM_STATUS_TTL,
            json.dumps(report, default=str),
        )
    except Exception:
        logger.debug("live feed pre-warm status write failed", exc_info=True)

    if not targets:
        # The common case, and it must stay cheap enough to be uninteresting:
        # one HGETALL, one HGETALL, five EXISTS, one SETEX, no build. The
        # sentinel string is unchanged on purpose — "nothing was live" and
        # "nothing was gone" are the same healthy state to every existing
        # reader, and `absent_labels` in the report is where the distinction
        # lives for anyone who needs it (gotcha #53: the zero-yield case must
        # still be legible, and it is, in the status payload).
        return "no_live_shapes"
    return sum(1 for s in shapes.values() if s.get("outcome") == "ok")


async def _prewarm_live_feed_shapes_task_result() -> dict[str, Any]:
    """Run live-feed republish and return a contract-bearing verdict dict (#14183)."""
    report_out: dict[str, Any] = {}
    raw = await _prewarm_live_feed_shapes(report_out=report_out)
    if isinstance(raw, dict):
        return raw
    if raw == "disabled":
        return {
            "terminal": "skipped",
            "reason": "disabled",
            "shapes_published": 0,
            "shapes_targeted": 0,
        }
    if raw == "no_live_shapes":
        return {
            "terminal": "complete",
            "reason": "no_live_shapes",
            "shapes_published": 0,
            "shapes_targeted": 0,
            "pass_wall_capped": False,
            "budget_left_s": report_out.get("budget_left_s"),
        }
    shapes = report_out.get("shapes") or {}
    total_targets = len(shapes)
    published = int(raw) if isinstance(raw, (int, float)) else 0
    pass_wall_capped = bool(report_out.get("pass_wall_capped"))
    if total_targets == 0:
        terminal, reason = "complete", "no_live_shapes"
    elif published == total_targets and not pass_wall_capped:
        terminal, reason = "complete", "all_shapes_published"
    elif published > 0:
        terminal = "partial"
        reason = "pass_wall_cap" if pass_wall_capped else "partial_shapes_published"
    else:
        terminal = "failed"
        reason = "pass_wall_cap_zero_published" if pass_wall_capped else "zero_shapes_published"
    return {
        "terminal": terminal,
        "reason": reason,
        "shapes_published": published,
        "shapes_targeted": total_targets,
        "pass_wall_capped": pass_wall_capped,
        "budget_left_s": report_out.get("budget_left_s"),
        "live_labels": report_out.get("live_labels", []),
        "absent_labels": report_out.get("absent_labels", []),
    }


async def _warm_season_answers(rc, slug: str, grid: dict, session) -> dict:
    """Publish the T2-1 season-answer projection for one warmed grid (#5058).

    Contained by design: every failure mode — a league with no config, no wins
    series, a Redis write that refuses, a shape the projector does not
    recognise — returns a summary and lets the grid warm carry on. The reader's
    fallback is the team row it already had.
    """
    from app.config.league_configs import get_league_config
    from app.tasks.season_answers_projection import write_season_answers_projection

    config = get_league_config(slug)
    if config is None:
        return {"outcome": "no_config"}
    try:
        return await write_season_answers_projection(rc, config, grid, session)
    except Exception as exc:  # noqa: BLE001 — a passenger never crashes the driver
        logger.exception("Season answers projection failed for %s", slug)
        return {"outcome": "error", "error": str(exc)[:200]}


#: #13609: how long a rebuild started by a reader may take. Builds measure 5 to 25 seconds;
#: the hourly pass is still the one that waits longer for a league that needs it.
GRID_REFRESH_TIMEOUT_S = 60.0


async def _refresh_playoff_grid(slug: str) -> dict:
    """Rebuild one league's grid because a reader was served an aging copy (#13609)."""
    from app.tasks.redis_state import get_redis_client

    if slug not in GRID_WARM_LEAGUES:
        return {"terminal": "skipped", "reason": "unknown_league"}
    result = await _warm_one_grid(get_redis_client(), slug, GRID_REFRESH_TIMEOUT_S)
    # An empty build is an answer too: three leagues have nothing to show out of season.
    built = result["outcome"] in {"ok", "empty"}
    return {"terminal": "complete" if built else "failed", "league": slug, **result}


async def _warm_one_grid(rc, slug: str, deadline_s: float) -> dict:
    """Build one league's grid and publish it. Returns what happened; never raises.

    🔴 An empty build never overwrites a good grid: the write owns the 24 h ``:stale`` mirror
    too, so an empty payload here does not merely fail to help, it removes the fallback.
    """
    import asyncio
    import time as _time

    from app.routes.playoffs import _grid_payload_usable, get_playoff_grid
    from app.tasks.base import get_task_session

    started = _time.monotonic()
    try:
        async with get_task_session() as session:
            result = await asyncio.wait_for(
                get_playoff_grid(slug, hours=None, top=10, debug=False, db=session),
                timeout=deadline_s,
            )
            # Publish only what the READER would accept as last-good.
            if not _grid_payload_usable(result):
                outcome = {
                    "outcome": "empty",
                    "duration_s": round(_time.monotonic() - started, 1),
                    "teams": len(result.get("teams") or [])
                    if isinstance(result, dict) else 0,
                    "columns": len(result.get("columns") or [])
                    if isinstance(result, dict) else 0,
                }
                logger.warning(
                    "Grid warm for %s built an unusable/empty payload in "
                    "%.1fs — keeping last-good (LAT-P131)",
                    slug, outcome["duration_s"],
                )
                return outcome

            payload = json.dumps(result, default=str)
            cache_key = f"bainluck:category:playoffs:{slug}"
            rc.setex(cache_key, 3600, payload)
            rc.setex(f"{cache_key}:stale", 86400, payload)
            _record_grid_market_ids(rc, slug, result)
            try:
                from app.services.league_context import write_league_context_from_grid_sync

                write_league_context_from_grid_sync(rc, slug, result)
            except Exception:
                logger.debug("league_context warm skipped for %s", slug, exc_info=True)
            outcome = {
                "outcome": "ok",
                "duration_s": round(_time.monotonic() - started, 1),
                "teams": len(result.get("teams") or []),
                "columns": len(result.get("columns") or []),
            }
            logger.info(
                "Warmed %s grid in %.1fs (%d teams)",
                slug, outcome["duration_s"], outcome["teams"],
            )
            # T2-1 (#5058). The season answers a team card carries are
            # elected here, off the reader's path, from the grid that
            # was just published — so the dropdown's "Make Playoffs"
            # and the grid page's cannot be two different numbers.
            #
            # 🔴 Rides the warm, never blocks it. The grid is the
            # load-bearing product and this is its passenger: any
            # failure is logged and the league is still `ok`. It is
            # also placed AFTER the grid write on purpose — a
            # projection that raised before `rc.setex` would take the
            # grid cache down with it.
            outcome["season_answers"] = await _warm_season_answers(rc, slug, result, session)
            return outcome
    except asyncio.TimeoutError:
        logger.error(
            "Grid warm TIMEOUT for %s after %.1fs — the request path will "
            "rebuild cold and may degrade (#1484)",
            slug, deadline_s,
        )
        return {
            "outcome": "timeout",
            "duration_s": round(_time.monotonic() - started, 1),
            "timeout_s": round(deadline_s, 1),
        }
    except Exception as exc:
        logger.exception("Failed to precompute %s grid", slug)
        return {
            "outcome": "error",
            "duration_s": round(_time.monotonic() - started, 1),
            "error": str(exc)[:200],
        }


async def _precompute_grids(report: dict | None = None):
    """Pre-warm championship grid caches for every league that can be built.

    #901: golf was missing from this warm list, so `/playoffs/golf` read an
    unwarmed `bainluck:category:playoffs:golf` key on every load → cold rebuild
    via ~15 sequential DataGolf calls (~12s) and frequent skeleton stalls. Golf
    is warmed here so the request path hits Redis like the other leagues.

    #1484 observability: every league's warm is now recorded with an explicit
    outcome (``ok`` / ``timeout`` / ``error`` / ``not_attempted``), its duration,
    and the team count it produced. Before this, a league whose warm timed out
    was swallowed into ``logger.exception`` and the return value listed only the
    SUCCESSES — so "MLB timed out at 120s" and "MLB was never reached because
    the task ran out of budget" were indistinguishable from the outside. That
    ambiguity is precisely why the MLB grid could sit cold for days. Nothing here
    tunes a time limit; it makes the limits' effects visible first.

    🔴 **LAT-P131 (P128-2): nine leagues were never warmed, and the request path
    is the only thing that had ever built them.** ``GRID_WARM_LEAGUES`` was
    ``["mlb","nba","nhl","golf"]``, so `/playoffs/nfl`, `/playoffs/ncaa-football`,
    `/playoffs/mls`, `/playoffs/epl`, `/playoffs/bundesliga`, `/playoffs/wnba` and
    the rest were warm only for as long as some earlier visitor's own rebuild
    survived — 3900 s in the fresh key, then 24 h in the labelled ``:stale``
    mirror, and then nothing. The first visitor after that paid the whole build
    on a route whose wall is 25 s, measured on production 2026-08-29:
    **ncaa-football 12.45 s, wnba 6.83 s, ncaa-women-basketball 7.83 s** cold on
    the ordinary path. **NFL straddles the wall** — three cache-bypassing
    rebuilds in a row returned 25.30 s/**503**, 8.65 s/200, 14.02 s/200, and two
    earlier ones returned **500** at 20.3 s each, which is not the 25 s wall at
    all but the database's own ``statement_timeout`` surfacing as a
    ``QueryCanceledError``. A week before the NFL season, that is the page.

    The warm beat is not a nicety for these leagues, it is the thing that makes
    them work: it builds under ``GRID_WARM_TIMEOUT_S`` — **five times the
    request's 25 s** — so the background job absorbs the variance that the
    request path can only report as a 500 or a 503.

    Two properties had to come with the widening, and neither is decoration:

    * **A pass budget.** Thirteen leagues under a per-league ceiling and no pass
      bound is a worst case of 1,560 s inside a task whose ``soft_time_limit`` is
      300. ``GRID_WARM_PASS_BUDGET_S`` bounds the section, and
      ``_prewarm_target_deadline`` divides what is LEFT by what is LEFT TO DO, so
      gotcha #34 cannot bite: every league is guaranteed at least
      ``budget / N`` in every order, and a league that finishes early hands its
      unspent time to the ones behind it. A league the budget never reached
      records ``budget_exhausted`` — **not** ``not_attempted`` and **not**
      ``timeout``, because #1484's entire point was that "never reached" and
      "tried and failed" must not look alike from the outside.
    * **An empty build never overwrites a good grid.** The publish now asks
      ``_grid_payload_usable`` — *the route's own read-side predicate* — whether
      the thing it is about to store is worth serving. It matters because the
      writer sets BOTH keys, including the 24 h ``:stale`` mirror: publishing a
      transiently-empty build would replace a working grid with one the reader
      then refuses as a fallback, turning a healthy page into a live rebuild —
      and for a league like NFL a live rebuild is the 503. Three leagues build
      empty today out of season (la-liga, champions-league,
      ncaa-women-basketball, all 0 teams / 0 columns when measured), so this is
      the ordinary case for a widened list, not a hypothetical.
    """
    from app.tasks.redis_state import get_redis_client
    import time as _time

    rc = get_redis_client()
    warmed = []
    leagues: dict[str, dict] = {
        slug: {"outcome": "not_attempted"} for slug in GRID_WARM_LEAGUES
    }
    if report is not None:
        report["grid_leagues"] = leagues
        report["grid_warm_timeout_s"] = GRID_WARM_TIMEOUT_S
        report["grid_pass_budget_s"] = GRID_WARM_PASS_BUDGET_S

    budget_left = float(GRID_WARM_PASS_BUDGET_S)
    for index, slug in enumerate(GRID_WARM_LEAGUES):
        # The per-league ceiling still applies; the pass budget can only ever
        # make a deadline SMALLER. Whichever binds, it is the one recorded.
        share = _prewarm_target_deadline(budget_left, len(GRID_WARM_LEAGUES) - index)
        deadline_s = min(float(GRID_WARM_TIMEOUT_S), share)
        if deadline_s <= 0:
            leagues[slug] = {
                "outcome": "budget_exhausted",
                "pass_budget_s": GRID_WARM_PASS_BUDGET_S,
            }
            logger.error(
                "Grid warm SKIPPED for %s — the %.0fs pass budget was spent "
                "before it was reached (LAT-P131)",
                slug, GRID_WARM_PASS_BUDGET_S,
            )
            continue

        started = _time.monotonic()
        leagues[slug] = {"outcome": "started"}
        try:
            leagues[slug] = await _warm_one_grid(rc, slug, deadline_s)
            if leagues[slug]["outcome"] == "ok":
                warmed.append(slug)
        finally:
            # Charge the pass for the wall time actually spent, whatever the
            # outcome. A `finally` and not four call sites: a league that raises
            # spends the budget exactly as a league that succeeds does, and the
            # one debt the budget must never miss is the expensive failure.
            budget_left = max(0.0, budget_left - (_time.monotonic() - started))

    if report is not None:
        report["grid_budget_left_s"] = round(budget_left, 1)
    return warmed


def _write_precompute_report(report: dict) -> None:
    """Persist the run report for the read-only admin rail. Never raises."""
    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client().setex(
            PRECOMPUTE_STATUS_KEY,
            PRECOMPUTE_STATUS_TTL,
            json.dumps(report, default=str),
        )
    except Exception as exc:
        logger.warning("Category precompute report write failed: %s", exc)


def _category_sections():
    """The sections of one category precompute, in run order."""
    return [
        ("politics", _precompute_politics),
        ("entertainment", _precompute_entertainment),
        ("economics", _precompute_economics),
        ("weather", _precompute_weather),
        ("golf", _precompute_golf),
        # Before "grids" on purpose: the comment below is load-bearing — the LAST
        # section starves first, and this one is a single parallel round trip
        # against an external API, not a 120s-budgeted database build.
        ("golf_schedule", _precompute_golf_schedule),
        ("grids", _precompute_grids),
    ]


def category_section_names() -> list[str]:
    """#12042: the names the hourly dispatcher sends, one task each, in order."""
    return [name for name, _ in _category_sections()]


#: #12042: set while ``precompute_discover_candidate_base`` runs (every 2 min, on
#: the same two-child worker, peaks ~280-330 MB). A category section that finds it
#: set waits its turn instead of building beside it. TTL = that task's hard limit.
DISCOVER_BASE_RUNNING_KEY = "bainluck:precompute:discover_base:running"
DISCOVER_BASE_RUNNING_TTL_S = 180


@contextlib.contextmanager
def mark_discover_base_running():
    """Hold the base-build flag for the duration of one build. Never raises."""
    token = uuid.uuid4().hex
    rc = None
    try:
        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client()
        rc.set(DISCOVER_BASE_RUNNING_KEY, token, ex=DISCOVER_BASE_RUNNING_TTL_S)
    except Exception as exc:
        logger.warning("discover base running flag not set: %s", exc)
        rc = None
    try:
        yield
    finally:
        if rc is not None:
            try:
                held = rc.get(DISCOVER_BASE_RUNNING_KEY)
                if (held.decode() if isinstance(held, bytes) else held) == token:
                    rc.delete(DISCOVER_BASE_RUNNING_KEY)
            except Exception as exc:
                logger.warning("discover base running flag not cleared: %s", exc)


def discover_base_running() -> bool:
    """Whether a base build holds the flag now. False when Redis can't say."""
    try:
        from app.tasks.redis_state import get_redis_client

        return bool(get_redis_client().exists(DISCOVER_BASE_RUNNING_KEY))
    except Exception:
        return False


def start_section_report() -> None:
    """#12042: open this hour's report before any section is sent. Never raises.

    Sections merge into the report already in Redis, so without a fresh one each
    hour a section that never ran (the worker killed first) would keep last
    hour's ``ok`` under this hour's ``generated_at``, and the rail would read it
    as fresh and complete. Every section starts ``not_attempted``.
    """
    now = datetime.now(timezone.utc).isoformat()
    order = category_section_names()
    _write_precompute_report(
        {
            "mode": "per_section",
            "started_at": now,
            "generated_at": now,
            "sections": {n: {"outcome": "not_attempted"} for n in order},
            "section_order": order,
        }
    )


def _merge_section_report(name: str, entry: dict, started_at: str) -> None:
    """#12042: fold one section's result into the shared run report. Never raises.

    Each section now runs as its own task, so two can finish at once; the merge
    is a WATCH transaction that retries, so neither result overwrites the other.
    """
    order = category_section_names()
    try:
        from redis.exceptions import WatchError

        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client()
        for _ in range(5):
            with rc.pipeline(transaction=True) as pipe:
                try:
                    pipe.watch(PRECOMPUTE_STATUS_KEY)
                    raw = pipe.get(PRECOMPUTE_STATUS_KEY)
                    try:
                        report = json.loads(raw) if raw else {}
                    except (TypeError, ValueError):
                        report = {}
                    if not isinstance(report, dict):
                        report = {}
                    old = report.get("sections") if isinstance(report.get("sections"), dict) else {}
                    sections = {n: old.get(n, {"outcome": "not_attempted"}) for n in order}
                    sections[name] = entry
                    now = datetime.now(timezone.utc).isoformat()
                    report.update(
                        mode="per_section",
                        sections=sections,
                        section_order=order,
                        started_at=report.get("started_at") or started_at,
                        generated_at=now,
                        finished_at=now,
                    )
                    pipe.multi()
                    pipe.setex(
                        PRECOMPUTE_STATUS_KEY,
                        PRECOMPUTE_STATUS_TTL,
                        json.dumps(report, default=str),
                    )
                    pipe.execute()
                    return
                except WatchError:
                    continue
        logger.warning("Category precompute report: %s not merged after 5 tries", name)
    except Exception as exc:
        logger.warning("Category precompute report merge failed: %s", exc)


async def _precompute_all_category_pages(only: str | None = None):
    """Precompute all category page caches.

    #1484: the run is now self-reporting. Each section records dispatch →
    start → success/failure with a duration, and the whole report is written to
    Redis even when a section blows up, so ``/api/admin/category-precompute/last``
    can answer "did the MLB grid warm actually run, and how long did it take?"
    without reading worker logs.

    #12042: ``only`` runs one section and merges its result into the report.
    The hourly beat sends one task per section, so the worker checks a child's
    memory after each section instead of after all seven.
    """
    import time as _time

    sections = _category_sections()
    if only is not None:
        sections = [(name, fn) for name, fn in sections if name == only]
        if not sections:
            raise ValueError(f"unknown category section: {only}")
    run_started = _time.monotonic()
    report: dict = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        # Ordered dispatch plan — a section still listed as "not_attempted" when
        # the report lands means the task died or ran out of budget before
        # reaching it (grids run LAST, so they starve first).
        "sections": {name: {"outcome": "not_attempted"} for name, _ in sections},
        "section_order": [name for name, _ in sections],
    }
    results = {}
    try:
        for name, fn in sections:
            started = _time.monotonic()
            report["sections"][name] = {"outcome": "started"}
            try:
                results[name] = (
                    await fn(report) if name == "grids" else await fn()
                )
                report["sections"][name] = {
                    "outcome": "ok",
                    "duration_s": round(_time.monotonic() - started, 1),
                    "result": results[name],
                }
            except Exception as exc:
                logger.exception("Failed to precompute %s category page", name)
                results[name] = "error"
                report["sections"][name] = {
                    "outcome": "error",
                    "duration_s": round(_time.monotonic() - started, 1),
                    "error": str(exc)[:200],
                }
    finally:
        # Written in `finally` so a soft-time-limit kill (SoftTimeLimitExceeded
        # is a BaseException-derived signal Celery raises in-thread) still
        # leaves evidence of exactly how far the run got.
        report["duration_s"] = round(_time.monotonic() - run_started, 1)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        if only is not None:
            _merge_section_report(only, report["sections"][only], report["started_at"])
        else:
            _write_precompute_report(report)

    logger.info("Category page precompute complete: %s", results)
    return {"status": "ok", "results": results}
