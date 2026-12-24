"""Cache policy for the season-market discovery query (LAT-P144, P136-1/P143-2).

Extracted out of `routes/events.py` under ruling 005 (extract-on-touch): this
queue changes when that query runs, so the policy comes out of the route into a
module that can be tested without a web request.

WHAT WAS MEASURED.

`GET /api/events/{id}/related-futures` is the event detail page's Bigger Picture
block. LAT-P136 gave the tier a shared cache and a mirror, and said in its own
docstring that **the build was not made faster** — "which of the 14-16 queries
dominates is a separate question ... it needs a production plan per event shape,
not a guess". It parked that as **P136-1**; LAT-P143 re-ranked the route as
**P143-2** at 34 requests over 5 s in 24 h, max 36,272 ms.

This is the answer to that question, and it is one query. Production
`pg_stat_statements`, 2026-08-30:

    SELECT futures_markets.id, futures_markets.market_tier FROM futures_markets ...
    8 fingerprints · 2,245 calls · mean 1,061 ms · max 30,773 ms · 2,381 s total

That is the `_tier_query` in `_build_related_futures` — the pass that answers
"which season-long markets belong to this sport". `EXPLAIN (ANALYZE, BUFFERS)`
on production, baseball, both shapes it takes:

    live/upcoming event   Bitmap Heap Scan   31,497 blocks    ~1,000 ms   ->  96 rows
    finished event        Parallel Seq Scan 126,177 blocks     3,413 ms   -> 400 rows

🔴 WHY IT CANNOT SIMPLY BE INDEXED, measured rather than assumed. The sport
predicate is a four-arm OR, and two of the arms match `external_id` by prefix
(`LIKE 'baseball%'` for Odds API rows, `ILIKE 'KXMLB%'`… for Kalshi tickers).
The database collation is `en_US.UTF-8`, so **a prefix `LIKE` cannot use a btree
index** — measured directly: `source='kalshi' AND external_id LIKE 'KXMLB%'`
takes a 126,137-block sequential scan, while the same bound written as an
explicit range uses `uq_futures_source_external` in 4 blocks. The range form is
NOT a substitute: it returned 0 rows where the `LIKE` returned 34,463, because
en_US collation is not byte order. That is exactly why Postgres refuses the
rewrite, and it is why an index here is a MIGRATION (`text_pattern_ops` or
trigram on `external_id`), not a query rewrite. Parked as **P144-1**.

🔴 AND WHY THE EXPENSIVE ARMS CANNOT JUST BE DROPPED. The tempting read is that
they are dead weight: for baseball the two `external_id` arms contribute
**zero** rows the indexed `llm_sport_category` arm does not already return, and
of 17,967 tier-1-4 open markets **17,966** carry a category. That read is wrong,
and it was checked across twelve sports before being discarded:

    americanfootball   the KX ticker arm adds 17 rows categorised 'other',
                       'economics', 'basketball', 'baseball', 'soccer'
    basketball         the KX ticker arm adds 1 row categorised 'football'
    tennis             the sport_id arm adds 46 rows categorised 'table_tennis'

So the arms are a working correction for classification gaps, and deleting them
would delete markets off the page. (The tennis 46 look like a *different* bug —
a `tennis%` sport-key prefix reaching table tennis — but that is a content
question for the MATCHING lane, not something a latency queue gets to decide.
Parked as **P144-2**.)

WHAT THIS MODULE CHANGES, AND WHY IT IS SOUND.

Not the query. **Who runs it.** Every input to that query derives from the
event's SPORT, not from the event:

    ext_id_patterns · compatible_sport_ids · llm_category · kalshi_roots
    is_womens / is_mens_specific                     <- all from `sport_key`
    rf_status_filter and the 90-day recency bound    <- from `event_is_finished`

Nothing else. So its result is shared by every event in the sport, and the
route was re-deriving it per event page: the second person to open a different
baseball game paid the same ~1,061 ms as the first. The cache key is therefore
exactly `(sport_key, event_is_finished)` — about two entries per sport, ~60 keys
for the whole site.

⚠️ THE ONE INPUT THAT IS NOT A PURE FUNCTION OF THE KEY, named rather than
glossed: the finished-event filter carries `updated_at >= NOW() - 90 days`, so
its boundary moves with the clock. A market can therefore sit up to `TTL_FOUND`
seconds past aging out of that window. The window is ninety days and the TTL is
five minutes, so the error is bounded at 0.004% of the window — but it is a real
approximation and it is the reason this is a short TTL rather than a long one.

TWO TTLs, WHICH IS A DECISION AND NOT AN OVERSIGHT.

  * `TTL_FOUND` (300 s) — a sport that HAS season markets. Tiers 1-4 are
    championship, conference, award and division markets: they are created and
    closed on the timescale of a season, so five minutes is far inside the rate
    at which the answer changes, and it is well under the mirror-age ceiling the
    event page already lives with.
  * `TTL_EMPTY` (60 s) — a sport that has NONE. This is cached, unlike the
    tier's *payload* cache which deliberately refuses to store `empty` answers,
    and the difference is the point. An empty payload is an answer shown to a
    reader ("this game has no futures"), so caching it would smuggle a content
    change into a latency change. An empty DISCOVERY is an internal index, and
    re-running a 1,061 ms scan to re-learn "still none" is the exact pathology
    this queue exists to remove — a boxing event measured 7.03 s to return 511
    bytes. It gets the SHORTER TTL so a sport recovers quickly once its markets
    are ingested: degrade to slightly-stale, never to a page that stays empty.

WHAT IS NOT DONE HERE, NAMED SO IT IS A DECISION.

  * **In-process L1 shield (#14074).** Decided originally against an L1 dict
    because the Redis round trip (~1 ms) is negligible beside a ~1 s query and
    two caches create a second staleness horizon. Reversed when production
    measured LRU `evicted-keys` on our 50 MB Redis dropping `TTL_FOUND`/`TTL_EMPTY`
    discovery keys before their TTL expired, triggering repeated cold scans. Each
    worker now keeps a small process-local OrderedDict copy (`L1_MAX_ENTRIES =
    128`) keyed by Redis client instance via `WeakKeyDictionary` and guarded by
    a `threading.Lock` (so concurrent thread calls stay safe). On `write`, the L1
    entry mirrors the exact `TTL_FOUND`/`TTL_EMPTY` horizon; on `read`, it caps
    to `min(L1_READ_CAP_S, remaining Redis PTTL)` so reads never extend a
    key past its remaining Redis lifetime.
  * **No warmer.** A miss costs what today costs, and the first reader of each
    sport pays it — which is already how the tier behaves.
  * **The series-market query at the bottom of the build shares the same
    expensive `sport_filters` OR** and is NOT covered here, because it also
    matches on both team names and so is not a function of the sport. Parked as
    **P144-3**.

ONE BUILDER PER SLOT (#2316, 2026-10-17).

The table under this query has doubled since the measurement above (1.9 GB
heap, 1.7M rows), and the FINISHED shape — whose status set admits every row —
is now a cold sequential scan. Production `pg_stat_statements` on 2026-10-17:
the two finished fingerprints averaged 19.2 s and 23.7 s (max 61.4 s), reading
83k-115k blocks from disk per call. The slow-event ring held 87 related-futures
requests since 2026-10-16 23:00Z whose single slowest statement was over 5 s,
and **27 of them started while another such statement was already running** —
several readers of one sport missing the same slot together, each paying for
its own copy of the scan and slowing the others down by competing for the same
disk.

So a miss now takes a short `single_flight` lease on the slot. The holder runs
the query and publishes as before. A reader that finds the lease held waits for
the holder's answer instead of running a second scan. It re-reads the slot
every `PEER_POLL_SECONDS` while the lease stands. If the lease disappears and
the slot is still empty, the holder ended without publishing (it failed, or
was cancelled), and the reader tries to take the lease itself. The query, the
key, the TTLs and what is stored are unchanged. The only thing that changes is
how many readers run the query at once.

Fails open, like the cache: no Redis, any lease error, or one poll slower than
`POLL_REDIS_BUDGET_SECONDS`, means the reader runs the query itself, exactly as
before. The wait is bounded by `BUILD_LEASE_TTL_SECONDS`, the longest any lease
can stand. A holder that keeps failing slowly is a degraded mode, not a hang:
each waiter takes over in turn, until its own deadline.

What this does NOT fix: the FIRST reader of each slot still pays the whole
scan. Only an index on the tier 1-4 rows removes that, and an index is a
migration (P144-1 above).
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import contextvars
import json
import logging
import threading
import time
import weakref

from app.utils import single_flight as _single_flight

logger = logging.getLogger(__name__)

#: This cache's Redis namespace. The `v1` is a generation marker: if the shape
#: of what is stored ever changes, bump it rather than teaching the reader to
#: understand two shapes.
CACHE_PREFIX = "bainluck:season_markets:v1:"
SERIES_CACHE_PREFIX = "bainluck:series_markets:v1:"

#: How long a NON-EMPTY discovery stays fresh. See the module docstring.
TTL_FOUND = 300

#: How long an EMPTY discovery stays fresh. Deliberately shorter than
#: `TTL_FOUND`, so a sport whose markets have just been ingested recovers in a
#: minute rather than five.
TTL_EMPTY = 60

#: Shared TTL for sport-level series presence (`_sport_has_open_series_markets`).
TTL_SERIES_FOUND = 300
TTL_SERIES_EMPTY = 180

#: Bounded SWR stale mirrors (#14074): preserve the 1-5 min fresh clocks
#: above while ensuring an expired discovery key serves immediately and
#: refreshes in the background instead of stalling readers on cold 3-4 s scans.
#:
#: #12529: these say how long a sport may go UNOPENED before its next reader
#: pays the scan. They were 10 to 60 minutes. Of the 230 builds over 2 s in the
#: 22 hours to 6:40 PM PT Dec 23, 195 (85%) would have been under 2 s without the
#: two discovery scans. The warm-up job cannot be what keeps the copies alive:
#: it shares the background queue, and two of its three runs expire unstarted.
#:
#: What an old copy can do to a page is bounded twice. Its ids are looked up again
#: before it is served (`RECHECK_AFTER_SECONDS`), and every serve starts a refresh,
#: so the next build has the new list. What one reader can miss is a market that
#: was listed in the quiet hours; a coming or live game's copy is the shorter one
#: for that reason. "None" and the series yes/no name no market.
STALE_FOUND_FINAL_TTL = 24 * 3600
STALE_FOUND_TTL = 6 * 3600
STALE_EMPTY_TTL = 24 * 3600
STALE_SERIES_FOUND_TTL = 24 * 3600
STALE_SERIES_EMPTY_TTL = 24 * 3600

#: A copy older than this has its ids looked up again before a reader gets it
#: (#12529). The route trusts a kept list: it does not ask again whether a market
#: is still open, so one that settled in the quiet hours would come back on a
#: coming game at its result, and one its provider withdrew at its last price.
#: An hour is how long a copy was trusted before it could live longer.
RECHECK_AFTER_SECONDS = 3600

#: The most that look-up may take. After that there is no copy and the reader
#: runs the scan, as before.
RECHECK_TIMEOUT_SECONDS = 2.0

#: Set where a page is built behind its reader. Nobody waits there, and the page is
#: saved for up to an hour, so a copy older than `RECHECK_AFTER_SECONDS` is not used:
#: the search runs, as it did when no copy lived that long.
NOBODY_WAITS: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "season_market_discovery_nobody_waits", default=False
)

#: In-process L1 shield against Redis LRU evictions (`evicted-keys` on Heroku
#: Redis) while staying strictly inside `TTL_FOUND`/`TTL_EMPTY` (and inside
#: Redis's remaining `PTTL` when seeding from `read`). Keyed per Redis client via
#: WeakKeyDictionary so distinct test clients stay isolated, and serialized with
#: `_L1_LOCK` because `read`/`write` run in worker threads.
L1_MAX_ENTRIES = 128
L1_READ_CAP_S = 120
_L1_LOCK = threading.Lock()
_L1_BY_CLIENT: weakref.WeakKeyDictionary[
    object, OrderedDict[str, tuple[float, list[int]]]
] = weakref.WeakKeyDictionary()


def _reset_l1_for_tests() -> None:
    """Clear in-process L1 discovery entries (test isolation helper)."""
    with _L1_LOCK:
        _L1_BY_CLIENT.clear()


def _l1_bucket(client: object, *, create: bool) -> OrderedDict[str, tuple[float, list[int]]] | None:
    try:
        bucket = _L1_BY_CLIENT.get(client)
        if bucket is None and create:
            bucket = OrderedDict()
            _L1_BY_CLIENT[client] = bucket
        return bucket
    except TypeError:
        return None


def _l1_read(client: object, key: str) -> list[int] | None:
    with _L1_LOCK:
        bucket = _l1_bucket(client, create=False)
        if not bucket:
            return None
        entry = bucket.get(key)
        if entry is None:
            return None
        expires_at, ids = entry
        if time.monotonic() >= expires_at:
            bucket.pop(key, None)
            return None
        if key in bucket:
            bucket.move_to_end(key)
        return list(ids)


def _l1_write(client: object, key: str, ids: list[int], ttl_s: float) -> None:
    if ttl_s <= 0:
        return
    with _L1_LOCK:
        bucket = _l1_bucket(client, create=True)
        if bucket is None:
            return
        bucket[key] = (time.monotonic() + ttl_s, list(ids))
        if key in bucket:
            bucket.move_to_end(key)
        while len(bucket) > L1_MAX_ENTRIES:
            bucket.popitem(last=False)


def _read_l1_ttl_s(client: object, key: str, max_ttl_s: int) -> float:
    """Bound read-seeded L1 TTL to Redis remaining PTTL (never outliving Redis)."""
    cap = float(min(max_ttl_s, L1_READ_CAP_S))
    pttl_fn = getattr(client, "pttl", None)
    if callable(pttl_fn):
        try:
            rem_ms = pttl_fn(key)
            if isinstance(rem_ms, (int, float)) and not isinstance(rem_ms, bool):
                if rem_ms == -2:
                    return 0.0
                if rem_ms > 0:
                    return min(cap, float(rem_ms) / 1000.0)
        except Exception as exc:
            # PTTL is only an upper-bound tightening check: if Redis does not
            # support it or the call errors, fall back to the bounded local cap
            # rather than failing the read or re-querying Postgres.
            logger.debug(
                "season-market discovery: pttl failed for %s (%s) — falling back to %ss cap",
                key,
                type(exc).__name__,
                cap,
            )
    return cap


def cache_key(sport_key: str, event_is_finished: bool) -> str:
    """The Redis key for one `(sport, finishedness)` pair.

    `event_is_finished` is part of the key, not a filter applied afterwards,
    because it selects a genuinely different query — a wider status set plus a
    90-day recency bound — and so a genuinely different answer.
    """
    shape = "final" if event_is_finished else "live"
    return f"{CACHE_PREFIX}{sport_key}:{shape}"


def stale_cache_key(sport_key: str, event_is_finished: bool) -> str:
    """Stale SWR mirror key for one `(sport, finishedness)` discovery slot."""
    shape = "final" if event_is_finished else "live"
    return f"{CACHE_PREFIX}stale:{sport_key}:{shape}"


def series_cache_key(
    sport_key: str,
    event_is_finished: bool,
    compatible_sport_ids: tuple[int, ...] = (),
) -> str:
    """The Redis key for one `(sport, finishedness, compatible_ids)` series check."""
    shape = "final" if event_is_finished else "live"
    compat = ",".join(str(sid) for sid in sorted(compatible_sport_ids))
    return f"{SERIES_CACHE_PREFIX}{sport_key}:{shape}:{compat}"


def stale_series_cache_key(
    sport_key: str,
    event_is_finished: bool,
    compatible_sport_ids: tuple[int, ...] = (),
) -> str:
    """Stale SWR mirror key for one `(sport, finishedness, compatible_ids)` series check."""
    shape = "final" if event_is_finished else "live"
    compat = ",".join(str(sid) for sid in sorted(compatible_sport_ids))
    return f"{SERIES_CACHE_PREFIX}stale:{sport_key}:{shape}:{compat}"


def _decode_series_flag(raw) -> bool | None:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="ignore")
    if raw == "1":
        return True
    if raw == "0":
        return False
    return None


def read_series(
    sport_key: str,
    event_is_finished: bool,
    compatible_sport_ids: tuple[int, ...] = (),
    rc=None,
) -> bool | None:
    """Read cached series-market presence (`True`/`False`), or `None` on miss."""
    client = rc if rc is not None else _client()
    if client is None:
        return None
    key = series_cache_key(sport_key, event_is_finished, compatible_sport_ids)
    try:
        raw = client.get(key)
    except Exception:
        logger.warning(
            "series-market discovery: read failed for %s — reader will probe",
            sport_key,
        )
        return None
    return _decode_series_flag(raw)


def read_series_stale(
    sport_key: str,
    event_is_finished: bool,
    compatible_sport_ids: tuple[int, ...] = (),
    rc=None,
) -> bool | None:
    """Read stale SWR mirror for series-market presence, or `None` on miss."""
    client = rc if rc is not None else _client()
    if client is None:
        return None
    key = stale_series_cache_key(sport_key, event_is_finished, compatible_sport_ids)
    try:
        if NOBODY_WAITS.get():
            # The flag carries no date; what is left of its life tells its age.
            age = STALE_SERIES_FOUND_TTL - client.pttl(key) / 1000
            if age > RECHECK_AFTER_SECONDS:
                return None
        raw = client.get(key)
    except Exception:
        return None
    return _decode_series_flag(raw)


def write_series(
    sport_key: str,
    event_is_finished: bool,
    has_series: bool,
    compatible_sport_ids: tuple[int, ...] = (),
    rc=None,
) -> bool:
    """Persist series-market presence in Redis (`TTL_SERIES_FOUND`/`TTL_SERIES_EMPTY` + stale)."""
    client = rc if rc is not None else _client()
    if client is not None:
        key = series_cache_key(sport_key, event_is_finished, compatible_sport_ids)
        stale_key = stale_series_cache_key(sport_key, event_is_finished, compatible_sport_ids)
        ttl = TTL_SERIES_FOUND if has_series else TTL_SERIES_EMPTY
        stale_ttl = STALE_SERIES_FOUND_TTL if has_series else STALE_SERIES_EMPTY_TTL
        val = "1" if has_series else "0"
        try:
            client.setex(key, ttl, val)
            try:
                client.setex(stale_key, stale_ttl, val)
            except Exception:
                # Best-effort SWR mirror write; primary cache key is already persisted.
                logger.debug("series-market discovery: stale mirror write failed for %s", sport_key, exc_info=True)
            return True
        except Exception:
            logger.warning("series-market discovery: write failed for %s", sport_key)
    return False


def _client():
    """The bounded shared client, or None. Never raises.

    Routed through `event_concept_cache.get_client` rather than hand-rolled:
    gotcha #39 — a sync Redis client with no socket timeout can freeze the
    event loop, and `get_redis_client()` is bounded by default.
    """
    try:
        from app.utils.event_concept_cache import get_client

        return get_client()
    except Exception:
        return None


def _coerce_int_list(value: object) -> list[int] | None:
    """Validate and copy a JSON list of non-boolean ints, returning None otherwise."""
    if not isinstance(value, list):
        return None
    out: list[int] = []
    for item in value:
        # `True` is an int in Python and would silently become market id 1.
        if isinstance(item, bool) or not isinstance(item, int):
            return None
        out.append(item)
    return out


def decode(raw) -> list[int] | None:
    """Turn a stored slot back into a list of market ids, or None.

    Pure, and separated from `read` so the validation can be tested without a
    Redis. Anything that is not a JSON list of ints reads as a MISS rather than
    as an empty answer — the two are different facts (gotcha #53) and only one
    of them may suppress a rebuild.
    """
    if raw is None:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except Exception:
            return None
    if not isinstance(raw, str):
        return None
    try:
        value = json.loads(raw)
    except Exception:
        return None
    return _coerce_int_list(value)


def ttl_for(market_ids: list[int]) -> int:
    """The TTL this answer earns — shorter when it is empty."""
    return TTL_FOUND if market_ids else TTL_EMPTY


def stale_ttl_for(market_ids: list[int], event_is_finished: bool) -> int:
    """How long the stale copy of this answer may be served (#12529)."""
    if not market_ids:
        return STALE_EMPTY_TTL
    return STALE_FOUND_FINAL_TTL if event_is_finished else STALE_FOUND_TTL


def read(sport_key: str, event_is_finished: bool, rc=None) -> list[int] | None:
    """The cached season-market ids for this sport, or None on any miss.

    Never raises: a cache that cannot be read must cost a rebuild, not a 500.
    """
    client = rc if rc is not None else _client()
    if client is None:
        return None
    key = cache_key(sport_key, event_is_finished)
    cached = _l1_read(client, key)
    if cached is not None:
        return cached
    try:
        raw = client.get(cache_key(sport_key, event_is_finished))
    except Exception:
        logger.warning(
            "season-market discovery: read failed for %s — reader will rebuild",
            sport_key,
        )
        return None
    decoded = decode(raw)
    if decoded is not None:
        _l1_write(client, key, decoded, _read_l1_ttl_s(client, key, ttl_for(decoded)))
    return decoded


def decode_stale(raw, *, now: float | None = None) -> list[int] | None:
    """Decode a stale SWR mirror payload once its primary freshness window has elapsed."""
    if raw is None:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except Exception:
            return None
    if not isinstance(raw, str):
        return None
    try:
        parsed = json.loads(raw)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    stale_after = parsed.get("stale_after")
    if isinstance(stale_after, bool) or not isinstance(stale_after, (int, float)):
        return None
    now_wall = time.time() if now is None else float(now)
    if now_wall < float(stale_after):
        return None
    return _coerce_int_list(parsed.get("ids"))


def _still_listed_statement(market_ids: list[int], event_is_finished: bool):
    """Which of these ids the scan would still return, by its own status and tier rule.

    The route's `rf_status_filter`, for ids that are already known: a primary-key
    look-up of at most 400 rows where the scan reads the table.
    """
    from sqlalchemy import or_, select

    from app.models.models import FuturesMarket

    statuses = ["open", "resolved", "closed"] if event_is_finished else ["open"]
    return select(FuturesMarket.id).where(
        FuturesMarket.id.in_(market_ids),
        FuturesMarket.market_tier.in_([1, 2, 3, 4]),
        or_(FuturesMarket.status.in_(statuses), FuturesMarket.status.is_(None)),
    )


def _recheck(market_ids: list[int], event_is_finished: bool) -> list[int] | None:
    """The ids of an old copy that still belong on the list, or None if we cannot tell.

    `read_stale` is sync and runs in a worker thread (`asyncio.to_thread`), so this
    has a loop of its own. That is safe because `get_task_session` opens a new
    connection for it and never touches the web pool, which belongs to another loop.
    """

    async def _look_up() -> set[int]:
        from app.tasks.base import get_task_session

        budget_ms = int(RECHECK_TIMEOUT_SECONDS * 1000)
        async with asyncio.timeout(RECHECK_TIMEOUT_SECONDS):
            async with get_task_session(statement_timeout_ms=budget_ms) as session:
                rows = await session.execute(
                    _still_listed_statement(market_ids, event_is_finished)
                )
                return {row.id for row in rows.all()}

    try:
        still_listed = asyncio.run(_look_up())
    except Exception as exc:
        logger.warning(
            "season-market discovery: an old copy could not be looked up again (%s) — reader will rebuild",
            type(exc).__name__,
        )
        return None
    return [market_id for market_id in market_ids if market_id in still_listed]


def read_stale(sport_key: str, event_is_finished: bool, rc=None) -> list[int] | None:
    """Read the bounded stale SWR mirror once the primary freshness window has elapsed.

    A copy older than `RECHECK_AFTER_SECONDS` comes back without the markets that
    have left the list since, or not at all when that cannot be looked up.
    """
    client = rc if rc is not None else _client()
    if client is None:
        return None
    key = stale_cache_key(sport_key, event_is_finished)
    cached = None if NOBODY_WAITS.get() else _l1_read(client, key)
    if cached is not None:
        return cached
    try:
        raw = client.get(key)
    except Exception:
        return None
    decoded = decode_stale(raw)
    if decoded is not None and _age_seconds(raw, decoded) > RECHECK_AFTER_SECONDS:
        if NOBODY_WAITS.get():
            return None
        decoded = _recheck(decoded, event_is_finished) if decoded else decoded
    if decoded is not None:
        stale_ttl = stale_ttl_for(decoded, event_is_finished)
        _l1_write(client, key, decoded, _read_l1_ttl_s(client, key, stale_ttl))
    return decoded


def _age_seconds(raw, ids: list[int]) -> float:
    """Seconds since the scan behind a stored copy that decoded to `ids`."""
    written_at = float(json.loads(raw)["stale_after"]) - ttl_for(ids)
    return max(0.0, time.time() - written_at)


def copy_age_seconds(sport_key: str, event_is_finished: bool, rc=None) -> float | None:
    """Seconds since this slot was last discovered, or None when no copy is held.

    For the warm-up job, so that a run spends its time on the sports that have
    no copy or an old one. Never raises: a copy that cannot be read counts as none.
    """
    client = rc if rc is not None else _client()
    if client is None:
        return None
    try:
        raw = client.get(stale_cache_key(sport_key, event_is_finished))
        ids = decode_stale(raw, now=float("inf"))
        return None if ids is None else _age_seconds(raw, ids)
    except Exception:
        return None


def _write_redis(
    client: object, sport_key: str, event_is_finished: bool, market_ids: list[int]
) -> bool:
    try:
        client.setex(
            cache_key(sport_key, event_is_finished),
            ttl_for(market_ids),
            json.dumps(list(market_ids)),
        )
    except Exception:
        logger.warning(
            "season-market discovery: write failed for %s", sport_key
        )
        return False
    return True


def _write_stale_redis(
    client: object, sport_key: str, event_is_finished: bool, market_ids: list[int]
) -> None:
    stale_ttl = stale_ttl_for(market_ids, event_is_finished)
    stale_key = stale_cache_key(sport_key, event_is_finished)
    try:
        encoded = json.dumps({
            "ids": [int(mid) for mid in market_ids],
            "stale_after": time.time() + ttl_for(market_ids),
        })
        client.setex(stale_key, stale_ttl, encoded)
    except Exception:
        # Best-effort SWR mirror write; primary discovery cache stays intact.
        logger.debug("season-market discovery: stale mirror write failed for %s", sport_key, exc_info=True)


def write(
    sport_key: str,
    event_is_finished: bool,
    market_ids: list[int],
    rc=None,
) -> bool:
    """Publish a discovery result. Returns whether the write was ATTEMPTED.

    Not whether Redis has it — the same honesty the sibling tier's `write`
    documents. Only the next read can establish durability.
    """
    client = rc if rc is not None else _client()
    if client is None:
        return False
    if not _write_redis(client, sport_key, event_is_finished, market_ids):
        return False
    _write_stale_redis(client, sport_key, event_is_finished, market_ids)
    _l1_write(
        client,
        cache_key(sport_key, event_is_finished),
        market_ids,
        ttl_for(market_ids),
    )
    return True


# ---------------------------------------------------------------------------
# One builder per slot (#2316)
# ---------------------------------------------------------------------------

#: How long one reader may hold the right to run a slot's discovery query.
#: Above the slowest discovery production has recorded (61.4 s,
#: `pg_stat_statements` 2026-10-17), so a holder that is still working is
#: never mistaken for a dead one. A holder killed mid-query (a dyno SIGKILL
#: skips its `finally`) leaves the lease to expire after this many seconds.
#: This is also the most a waiting reader can wait.
BUILD_LEASE_TTL_SECONDS = 75

#: How often a waiting reader re-reads the slot. Each poll is TWO synchronous
#: Redis round trips on the event loop (the slot GET and the lease EXISTS), so a
#: waiter costs 8 sync ops a second for as long as the holder's scan runs.
PEER_POLL_SECONDS = 0.25

#: The most one poll's round trips may take before the waiter stops waiting.
#: The poll's calls are synchronous, so a Redis that is slow WITHOUT erroring
#: (100 ms an op) would block this worker's whole event loop for most of every
#: second, for the holder's 19-24 s scan. Over this budget the waiter fails open
#: and runs the query itself, exactly as before #2316. A healthy Redis answers a
#: poll in a few milliseconds.
POLL_REDIS_BUDGET_SECONDS = 0.05


def build_task_name(sport_key: str, event_is_finished: bool) -> str:
    """The `single_flight` task name for one slot.

    One lease per cache key, never per sport: the live and finished shapes are
    different queries with different answers (see `cache_key`), so one must
    never wait for the other.
    """
    shape = "final" if event_is_finished else "live"
    return f"season_markets:{shape}:{sport_key}"


async def _claim_or_await_slot(
    task: str,
    read_fn,
    *,
    label: str,
    sport_key: str,
    rc=None,
    max_wait_seconds: float | None = None,
    sleep=asyncio.sleep,
    clock=time.monotonic,
):
    """Shared single-flight lease claim / waiter loop for discovery slots."""
    client = rc if rc is not None else await asyncio.to_thread(_client)
    if client is None:
        return None, None
    wait_bound = (
        BUILD_LEASE_TTL_SECONDS
        if max_wait_seconds is None
        else min(float(BUILD_LEASE_TTL_SECONDS), max(0.0, float(max_wait_seconds)))
    )
    deadline = clock() + wait_bound
    while True:
        lease = await asyncio.to_thread(
            _single_flight.acquire, task, BUILD_LEASE_TTL_SECONDS, rc=client
        )
        if lease.acquired:
            if lease.token is None:
                return None, None
            cached = await asyncio.to_thread(read_fn, client)
            if cached is not None:
                await asyncio.to_thread(_single_flight.release, lease, rc=client)
                return cached, None
            return None, lease
        while True:
            poll_started = clock()
            cached = await asyncio.to_thread(read_fn, client)
            if cached is not None:
                return cached, None
            if clock() >= deadline:
                logger.warning(
                    "%s: waited %.1fs for a peer's %s build and got nothing — running it here",
                    label,
                    wait_bound,
                    sport_key,
                )
                return None, None
            try:
                held = bool(await asyncio.to_thread(client.exists, lease.key))
            except Exception:
                return None, None
            poll_seconds = clock() - poll_started
            if poll_seconds > POLL_REDIS_BUDGET_SECONDS:
                logger.warning(
                    "%s: one poll for %s took %.3fs (budget %ss) — Redis is slow, running the build here",
                    label,
                    sport_key,
                    poll_seconds,
                    POLL_REDIS_BUDGET_SECONDS,
                )
                return None, None
            if not held:
                break
            await sleep(PEER_POLL_SECONDS)


async def claim_or_await(
    sport_key: str,
    event_is_finished: bool,
    rc=None,
    *,
    max_wait_seconds: float | None = None,
    sleep=asyncio.sleep,
    clock=time.monotonic,
):
    """After a MISS: take the slot's build lease, or wait for whoever holds it."""
    return await _claim_or_await_slot(
        build_task_name(sport_key, event_is_finished),
        lambda c: read(sport_key, event_is_finished, rc=c),
        label="season-market discovery",
        sport_key=sport_key,
        rc=rc,
        max_wait_seconds=max_wait_seconds,
        sleep=sleep,
        clock=clock,
    )


async def claim_or_await_series(
    sport_key: str,
    event_is_finished: bool,
    compatible_sport_ids: tuple[int, ...] = (),
    rc=None,
    *,
    max_wait_seconds: float | None = None,
    sleep=asyncio.sleep,
    clock=time.monotonic,
):
    """After a series-presence MISS: claim lease or await peer result."""
    compat_tuple = tuple(sorted(compatible_sport_ids))
    shape = "final" if event_is_finished else "live"
    compat_tag = ",".join(str(sid) for sid in compat_tuple)
    task = f"series_markets:{shape}:{sport_key}:{compat_tag}"
    return await _claim_or_await_slot(
        task,
        lambda c: read_series(sport_key, event_is_finished, compat_tuple, rc=c),
        label="series-market discovery",
        sport_key=sport_key,
        rc=rc,
        max_wait_seconds=max_wait_seconds,
        sleep=sleep,
        clock=clock,
    )


def release_build(lease, rc=None) -> bool:
    """Release a lease from `claim_or_await`. Compare-and-delete; never raises.

    Through this module's client, the one the claim was taken with, rather
    than letting `single_flight` open its own.
    """
    if lease is None:
        return False
    client = rc if rc is not None else _client()
    return client is not None and _single_flight.release(lease, rc=client)
