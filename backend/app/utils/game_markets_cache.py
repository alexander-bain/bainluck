"""Cache policy for the `/api/events/{id}/game-markets` tier (#1587, LAT-P121).

Extracted out of `routes/events.py` under ruling 005 (extract-on-touch): this
queue changes the tier's serve decision, its fallback and its write path, so the
policy comes out of the route into a module that can be tested without a web
request, and the tier converts to the cache envelope
(`docs/contracts/cache-envelope.md`) on its way through.

WHAT WAS WRONG, and it is not the build cost.

`GET /api/events/{id}/game-markets` is the SECOND request of the event detail
page — the page where the probability a person came for actually lives, and one
of the four north-star tasks. #1587 measured it on production at **2.25 s for
8.5 KB**: a small payload and a slow response, which points at the build.

But the reason a person pays that build is the cache, not the query. The tier's
only cache was:

    _game_markets_cache: dict[int, tuple[float, str, dict]] = {}
    _GAME_MARKETS_MAX_SIZE = 30

— a **process-global dict of thirty entries**. Three properties follow, and each
of them is a reason almost nobody ever gets a hit:

  * It is per PROCESS. `WEB_CONCURRENCY=2` means two Uvicorn workers per dyno,
    and there is more than one dyno, so a warm entry is visible to a fraction of
    requests even for a game everyone is watching. Two people opening the same
    game a second apart routinely land on different workers and both pay 2.25 s.
  * It holds THIRTY events, evicted oldest-first, for a site whose feed shows
    dozens of games at once. On any busy evening the entry for the game you are
    about to open has already been evicted by the games somebody else opened.
  * It dies with the process. Every deploy, every dyno cycle, every Heroku
    restart empties it, and the first reader of every game pays full price again.

So the tier had no shared cache at all, and — the part that actually costs the
wait — **no mirror**: a miss has never had anything to serve except a full
rebuild. This is the same shape LAT-P021 fixed for `/api/event/{key}` (#1107)
and #1651 records for `hub.py`: *while a miss costs a build, a slow enough build
has no exit via user traffic.*

WHAT THIS MODULE CHANGES.

  1. A SHARED slot in Redis, so the second person to open a game anywhere on the
     fleet gets what the first one built. The in-memory dict is kept as an L1 in
     front of it — it is faster than a Redis round trip and it is not the defect.
  2. A 24h mirror that is a first-class SERVE path, not an error handler. On a
     primary miss the reader gets the mirror immediately and exactly one
     background rebuild is scheduled behind it (`_serve_stale_and_refresh`,
     already in `routes/events.py` three lines above the dict this replaces).
  3. The five envelope fields on the stored artifact, so a served payload
     discloses when its content was computed, how far into reality the build had
     got, and whether it is live or stale.

🔴 THE MIRROR IS AGE-BOUNDED BY STATUS, AND THAT IS NOT DECORATION.
This payload is a function of the CLOCK as well as of the database: it filters
player props through `prop_window_closed` and it publishes
`served_event_status(...)`. A 24h-old mirror of a LIVE game would show prop
windows that closed hours ago — a formatting lie of exactly the kind the
FORMATTING pillar exists to stop, arriving through a latency fix. So the mirror
is only served while it is younger than `STALE_SERVE_CEILING` x the tier's own
fresh TTL for that payload (150 s live or awaiting results, 25 min when a result
is still awaited more than an hour after the final, 5 h for other finals); past
that the reader blocks
and rebuilds, which is the pre-existing behaviour. A permanently-failing refresh
degrades to slow, never to wrong. The ceiling multiple is LAT-P116's, from the
same file, deliberately: two serve-stale ceilings in one route that disagree
would be a coin flip about which one a reader gets.

WHAT IS NOT DONE HERE, NAMED SO IT IS A DECISION.
  * The build is not made faster. #1587's 2.25 s is untouched; what changes is
    how many people pay it. Whether the roster/ILIKE arms can be cheapened is a
    separate question and it needs a production plan, not a guess.
  * No negative caching. `cache_keys` carries a `negative` slot and this tier
    does not use it: a 404 here means the event id does not exist, which is not
    a load-bearing cost, and a negative slot that outlives an event's creation
    would be a new bug for no measured win.
  * No warmer. Serve-stale needs no schedule to fail (LAT-P116's note): the
    rebuild is triggered BY the request that would otherwise have paid for it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.utils.log_safe import log_safe
from app.utils.db_session_identity import (
    UNKNOWN_BUILD,
    current_build_id as current_build_id,
)
from app.utils.cache_envelope_store import (
    AVAILABILITY_LIVE,
    AVAILABILITY_STALE_OK,
    ENVELOPE_FIELD,
    STALE_TTL as _SHARED_STALE_TTL,
    ConceptCacheKeys,
    cache_keys,
    get_client,
    payload_age_seconds,
    read_slot,
    stamp_envelope,
    with_availability,
    write_payload,
)

logger = logging.getLogger(__name__)

#: This tier's own Redis namespace. `cache_keys` takes a prefix precisely so a
#: second customer does not have to move its keys or re-derive the four-key
#: layout (its docstring names #1651 as the first such case; this is the second).
# #12581 / 157-A: old primary AND mirror payloads must not re-warm the
# standard-only reader with Protected rows, even on an unknown local build.
CACHE_PREFIX = "bainluck:game_markets:standard_props_v2:"

#: Fresh TTL for a game that has not finished. **Unchanged at 30 s** — it is
#: `_GAME_MARKETS_LIVE_TTL`, the number the in-memory dict already used. This
#: ship is about who can see a cached copy and what a miss costs, not about how
#: fresh the content is, so the freshness rule is carried across verbatim.
FRESH_TTL_LIVE = 30

#: Fresh TTL for a finished game whose payload has no pending results.
FRESH_TTL_FINAL = 3600

# Allow one extra grading interval after the 30-minute settlement target.
PENDING_RESULTS_REFRESH_WINDOW = timedelta(hours=1)
PENDING_RESULTS_REFRESH_FIELD = "refresh_pending_results"

#: #14368: some results land after that first hour, and the page then held its old
#: copy for up to an hour more. Until a day after the final, a page that still waits
#: for a result is built again after five minutes. It stops there because a few rows
#: never get one (a player who did not play).
LATE_RESULTS_REFRESH_WINDOW = timedelta(hours=24)
LATE_RESULTS_REFRESH = "late"
FRESH_TTL_LATE_RESULTS = 300

#: The mirror. **Imported, not re-declared.** `write_payload` does not
#: parameterize the stale TTL — "the mirror's job is to outlive an outage, and
#: that is the same job for every tier" — so a 86400 written here would be a
#: second constant that the writer never reads and that nothing compares. This
#: name exists so a reader of this tier can see the number; it IS the shared one.
STALE_TTL = _SHARED_STALE_TTL

#: How far past its fresh TTL a mirror may still be served while a rebuild runs
#: behind it. 5x, which is `_STALE_SERVE_CEILING` in `routes/events.py` — see
#: the module docstring for why it is deliberately the same number.
STALE_SERVE_CEILING = 5

#: The statuses that mean the game is over. Same tuple the in-memory cache used
#: for its "cache indefinitely" branch, so finality does not acquire a second
#: definition on the way into Redis.
FINAL_STATUSES = frozenset({"completed", "closed"})

#: Additive envelope field, outside the contract's five: the RAW `Event.status`
#: the payload was built from. The serve decision needs it (the ceiling is
#: per-status) and it cannot be re-derived from the body, whose `status` is
#: `served_event_status`' presentation value and not the row's.
SOURCE_STATUS_FIELD = "source_status"

#: Additive envelope field: WHICH DEPLOY BUILT THIS PAYLOAD (#6355).
#:
#: 🔴 A RELEASE DEFEATS ITS OWN CACHE CLEAR, and this field is the fix.
#:
#: Timestamped on production 2026-09-15: #6312 merged at 10:44:23Z, release
#: v4579 came up at 10:59:23Z with an EMPTY L1 dict — and that is exactly the
#: moment this Redis slot is most likely to still hold a PRE-SHIP body, because
#: a deploy restarts the process and does nothing at all to Redis. The first
#: read after the release re-warmed L1 *from* the stale slot, and
#: `/api/events/15306857/game-markets` went on serving `spreads: 0` at `db=0.0`
#: while the release containing the fix that makes it 4 was the running release.
#:
#: The two tiers' invalidation was ANTI-CORRELATED with the deploy. Age alone
#: cannot express "built by code that no longer exists", because the payload was
#: young — it was WRONG. So the slot carries the build that produced it and
#: `read` refuses a slot from another build.
#:
#: Absent on every payload written before this shipped, which is why
#: `payload_is_current_build` FAILS OPEN — see its note.
#:
#: WHY NOT `generation`, WHICH ALREADY REFUSES PAYLOADS "BUILT BY CODE WE NO
#: LONGER RUN"? Because that one is bumped BY HAND, and deliberately so: it
#: versions the payload's SHAPE and MEANING, and `event_concept_cache` bumps it
#: when e.g. `quality` changed what it meant (2 -> 3). #6355's payload had the
#: right shape and the right meaning. It was built by code with a BUG, and the
#: fix changed only its CONTENT — so nobody would have bumped `generation` for
#: #6312, and a mechanism that depends on remembering is the failure mode, not
#: the fix. The two are complements: `generation` is the deliberate, curated
#: break; `build_id` is the automatic one that costs no one a decision. Both are
#: additive envelope fields, and `envelope_defect` validates the five contract
#: fields by presence rather than rejecting extras, so this one rides along the
#: way `source_status` and `quality_reasons` already do.
BUILD_FIELD = "build_id"

#: Bump whenever `/api/events/{id}/game-markets` response shape or scoring changes
#: so cached payloads built for an older shape/formula are bypassed without
#: cold-starting caches on unrelated code releases.
GAME_MARKETS_CACHE_VERSION: int = 3


def current_cache_version() -> str:
    """Return the explicit shape/scoring version for game-markets cache entries."""
    return f"gm-v{GAME_MARKETS_CACHE_VERSION}"

#: Body key the finished-game winner quote rides on (`final_game_winner_quote`).
#: Non-null means a venue contract behind a FINAL game is still open (#10610).
OPEN_WINNER_QUOTE_FIELD = "open_winner_quote"


def is_final(status: Any) -> bool:
    """True when `status` is a finished game, by the tier's own definition."""
    return str(status or "").lower() in FINAL_STATUSES


def fresh_ttl(status: Any) -> int:
    """The fresh TTL this payload's status earns."""
    return FRESH_TTL_FINAL if is_final(status) else FRESH_TTL_LIVE


def holds_open_winner_quote(payload: Any) -> bool:
    """True when a payload still carries an outstanding winner quote (#10610)."""
    return isinstance(payload, dict) and payload.get(OPEN_WINNER_QUOTE_FIELD) is not None


#: A row without a result: never answered, or marked "no result" because the venue
#: called it off. The venue can still name a winner for the second kind (#6564).
_NO_RESULT_YET = (None, "ungradeable_result")


def _has_ungraded_rows(rows: Any) -> bool:
    return isinstance(rows, list) and any(
        isinstance(row, dict)
        and "resolution_source" in row
        and row["resolution_source"] in _NO_RESULT_YET
        and row.get("hit") is None
        for row in rows
    )


def _has_pending_results(payload: dict[str, Any]) -> bool:
    # The stream also names still-open markets with no visible row. A closed
    # market can be off the stream and still be waiting for a grade.
    if payload.get("stream_market_ids") or any(
        _has_ungraded_rows(payload.get(bucket))
        for bucket in (
            "totals",
            "team_totals",
            "player_props",
            "spreads",
            "period_markets",
            "other",
        )
    ):
        return True
    matchups = payload.get("matchups")
    return isinstance(matchups, list) and any(
        isinstance(matchup, dict) and _has_ungraded_rows(matchup.get("outcomes"))
        for matchup in matchups
    )


def mark_pending_results_refresh(
    payload: dict[str, Any], completed_at: datetime | None, *, now: datetime
) -> None:
    """Choose the refresh policy once, while the build has the game's final time."""
    if not isinstance(completed_at, datetime):
        return
    if completed_at.tzinfo is None:
        completed_at = completed_at.replace(tzinfo=timezone.utc)
    since_final = now - completed_at
    if (
        timedelta() <= since_final < LATE_RESULTS_REFRESH_WINDOW
        and _has_pending_results(payload)
    ):
        payload[PENDING_RESULTS_REFRESH_FIELD] = (
            True
            if since_final < PENDING_RESULTS_REFRESH_WINDOW
            else LATE_RESULTS_REFRESH
        )


def payload_fresh_ttl(status: Any, payload: Any) -> int:
    """Apply the same refresh policy in Redis and the in-process cache.

    Event 15324542 still showed an open quote at 99% 22 minutes after the venue
    resolved the market (#10610). The shorter TTL lets the result reach the page.
    """
    if is_final(status) and isinstance(payload, dict):
        refresh = payload.get(PENDING_RESULTS_REFRESH_FIELD)
        if holds_open_winner_quote(payload) or refresh is True:
            return FRESH_TTL_LIVE
        if refresh == LATE_RESULTS_REFRESH:
            return FRESH_TTL_LATE_RESULTS
    return fresh_ttl(status)


def stale_serve_ceiling_seconds(status: Any, payload: Any = None) -> int:
    """How old a mirror of a payload with `status` may be and still be served.

    `payload` is optional so a caller with only a status (`related_futures_cache`)
    keeps the status-only ceiling; a game-markets body passes itself (#10610).
    """
    return STALE_SERVE_CEILING * payload_fresh_ttl(status, payload)


def primary_outlived_fresh_ttl(payload: Any, now: datetime | None = None) -> bool:
    """Has a primary slot outlived the TTL its body earns?

    Redis expires the primary at whatever TTL it was WRITTEN with, so for every
    payload whose TTL is still its status TTL the key's own expiry is the bound
    and this returns False — live and scheduled reads are unchanged.

    Apply the shorter TTL to pending results even when an older writer gave
    the slot the full hour. An unknown age sends the read to the mirror check,
    which also requires a parseable creation time.
    """
    status = source_status_of(payload)
    ttl = payload_fresh_ttl(status, payload)
    if ttl >= fresh_ttl(status):
        return False
    age = payload_age_seconds(
        payload, now if now is not None else datetime.now(timezone.utc)
    )
    return age is None or age >= ttl


def keys_for(event_id: int) -> ConceptCacheKeys:
    """Every Redis key one event's game-markets payload owns."""
    return cache_keys(str(event_id), prefix=CACHE_PREFIX)


def stamp(
    response: dict[str, Any],
    *,
    source_status: Any,
    created_at: datetime | None = None,
    lifecycle_watermark: datetime | None = None,
) -> dict[str, Any]:
    """Attach the producer half of the envelope, plus this tier's raw status.

    Pure. `availability` stays None here on purpose — it is the SERVE decision
    and the same stored bytes are `live` from the primary and `stale_ok` from the
    mirror, so it is stamped on the way out by `with_availability`.
    """
    enveloped = stamp_envelope(
        response,
        created_at=created_at or datetime.now(timezone.utc),
        lifecycle_watermark=lifecycle_watermark,
    )
    envelope = dict(enveloped.get(ENVELOPE_FIELD) or {})
    envelope[SOURCE_STATUS_FIELD] = str(source_status or "")
    envelope[BUILD_FIELD] = current_cache_version()
    enveloped[ENVELOPE_FIELD] = envelope
    return enveloped


def build_id_of(payload: Any) -> str:
    """The build that produced a stored payload, or `""` when it does not say."""
    if not isinstance(payload, dict):
        return ""
    envelope = payload.get(ENVELOPE_FIELD)
    if not isinstance(envelope, dict):
        return ""
    return str(envelope.get(BUILD_FIELD) or "")


def payload_is_current_version(payload: Any) -> bool:
    """Was this payload built under ``current_cache_version()``? (#13573 / #6355)

    Fails open in both directions (`UNKNOWN_BUILD` or missing stamp) so
    un-stamped payloads or environments without a version fail open. Old
    deploy-SHA stamps (e.g. ``v6636``) differ from ``gm-v1`` and are refused
    once, while unrelated releases keep valid entries warm.
    """
    stored = build_id_of(payload)
    if not stored or stored == UNKNOWN_BUILD:
        return True
    running = current_cache_version()
    if not running or running == UNKNOWN_BUILD:
        return True
    return stored == running


payload_is_current_build = payload_is_current_version


def source_status_of(payload: Any) -> str:
    """The raw status a stored payload was built from, or `""` when absent.

    An absent field reads as not-final, which picks the SHORTER ceiling. That
    direction is deliberate: an unknown-status mirror is treated as if it were
    live, so the failure mode of a missing field is a rebuild, never a stale
    live payload.
    """
    if not isinstance(payload, dict):
        return ""
    envelope = payload.get(ENVELOPE_FIELD)
    if not isinstance(envelope, dict):
        return ""
    return str(envelope.get(SOURCE_STATUS_FIELD) or "")


def mirror_is_servable(
    payload: Any, now: datetime | None = None
) -> tuple[bool, str]:
    """Is this mirror young enough to serve? Returns `(servable, reason)`.

    The reason is returned rather than logged so a test can assert WHICH branch
    fired — "too old" and "no timestamp" are different facts about the tier and a
    bool collapses them.
    """
    if not isinstance(payload, dict):
        return False, "absent"
    age = payload_age_seconds(
        payload, now if now is not None else datetime.now(timezone.utc)
    )
    if age is None:
        # No `created_at` we can parse. The contract's whole point is that a
        # payload which cannot say when it was computed must not be served as
        # though it could — and here it would additionally be served under an
        # age bound that we are unable to evaluate.
        return False, "no_created_at"
    ceiling = stale_serve_ceiling_seconds(source_status_of(payload), payload)
    if age > ceiling:
        return False, "too_old"
    return True, "fresh_enough"


def read(event_id: int, rc=None) -> tuple[dict[str, Any] | None, str]:
    """Read the tier for `event_id`. Returns `(body, state)`.

    `state` is one of `live`, `stale_ok`, `stale_too_old`, `stale_build`, `miss`
    — the serve decision, made here and published in the body's envelope, never
    re-derived by a consumer (contract rule 1).

    `stale_build` (#6355) is its own state and not folded into `miss` on
    purpose: "there was nothing cached" and "there was something cached and a
    deploy made it a lie" are different facts about the tier, and only the
    second one is supposed to be rare. A counter on the wrong one of those reads
    as a healthy cache.

    Never raises: every Redis helper below is best-effort by construction, and a
    cache that cannot be read must cost a rebuild, not a 500.
    """
    client = rc if rc is not None else get_client()
    if client is None:
        return None, "miss"
    keys = keys_for(event_id)

    primary = read_slot(client, keys.primary)
    if (
        primary is not None
        and payload_is_current_version(primary)
        and primary_outlived_fresh_ttl(primary)
    ):
        # A final body awaiting results takes the mirror path after 30 s (5 min
        # once the final is an hour old). After 5x that from the original build
        # even that path must rebuild.
        primary = None
    if primary is not None:
        if payload_is_current_version(primary):
            return with_availability(primary, AVAILABILITY_LIVE), "live"
        # #6355: young, and built by code that is no longer running. NOT demoted
        # to the mirror path — the mirror is the same bytes from the same dead
        # build, so serving it stale would launder the pre-ship payload through
        # a second door and call it a policy. A rebuild is the only honest exit.
        #
        # Affordable, and measured rather than assumed: eight cold builds on
        # production 2026-09-15 ran 73 / 110 / 159 / 170 / 207 / 299 / 722 /
        # 2013 ms — a ~190 ms median, not the 2.25 s this tier was built for.
        # It is paid once per event per release, by the small set of events
        # whose slot is still fresh at the moment of a deploy.
        # ⚠️ NEITHER `event_id` NOR THE STORED BUILD IS INTERPOLATED, and that is
        # not an oversight. CodeQL grades a path parameter reaching a log line
        # `py/log-injection` at MEDIUM severity — a notice-32 refuse — and it
        # grades the string read back out of Redis the same way. The first push
        # of this change carried both and CodeQL flagged both; the house rule
        # (`routes/events.py`, `league_futures.py`, `tournaments._log_slug`) is
        # to log a value we sourced ourselves or nothing at all.
        #
        # Nothing diagnostic is actually lost. `current_cache_version()` is internal
        # and not a taint source, the interesting signal here
        # is the COUNT of these lines just after a version bump rather than which
        # event, and the refused payload names its own version in the envelope
        # this module publishes (`cache.build_id`).
        logger.info(
            "game-markets: a slot built for another cache version was refused "
            "(running cache version %s) — rebuilding",
            current_cache_version(),
        )
        return None, "stale_build"

    mirror = read_slot(client, keys.stale)
    if mirror is None:
        return None, "miss"
    if not payload_is_current_version(mirror):
        # `event_id` is deliberately absent for the reason given on the primary
        # branch above. The sibling line below it DOES carry the id and is the
        # pre-existing `py/log-injection` alert already open against this file
        # on master — tolerated debt that a new line must not add to.
        logger.info(
            "game-markets: a mirror built for another cache version was refused "
            "(running cache version %s) — reader will rebuild",
            current_cache_version(),
        )
        return None, "stale_build"
    servable, reason = mirror_is_servable(mirror)
    if not servable:
        logger.info(
            "game-markets mirror for %s refused (%s) — reader will rebuild",
            log_safe(event_id),
            reason,
        )
        return None, "stale_too_old"
    return with_availability(mirror, AVAILABILITY_STALE_OK), "stale_ok"


def write(event_id: int, enveloped: dict[str, Any], rc=None) -> bool:
    """Publish a stamped payload to both slots (zlib-compressed when large). Returns whether it was ATTEMPTED.

    `write_payload` swallows its own Redis failures and returns None, so the
    honest thing this can report is "there was a client and we handed it the
    bytes", not "Redis has them". A caller must not read the return value as
    durability — the next read is the only thing that can establish that.
    """
    client = rc if rc is not None else get_client()
    if client is None:
        return False
    write_payload(
        client,
        keys_for(event_id),
        enveloped,
        primary_ttl=payload_fresh_ttl(source_status_of(enveloped), enveloped),
    )
    return True


async def compute_watermark(db, market_ids: list[int]) -> datetime | None:
    """The newest upstream fact this payload reflects (contract field 5).

    `max(FuturesMarket.updated_at)` over exactly the markets the payload was
    assembled from. One indexed aggregate over a handful of primary keys, run
    only on a BUILD — which already costs seconds — and never on a serve.

    A watermark we could not compute reads as null. Per the contract that is a
    published answer, and it is the honest one: coercing something else would put
    a fabricated freshness claim on the payload.
    """
    if not market_ids:
        return None
    try:
        from sqlalchemy import func, select

        from app.models.models import FuturesMarket

        newest = await db.scalar(
            select(func.max(FuturesMarket.updated_at)).where(
                FuturesMarket.id.in_(market_ids)
            )
        )
    except Exception:
        logger.warning("game-markets: watermark query failed", exc_info=True)
        return None
    if not isinstance(newest, datetime):
        return None
    return newest if newest.tzinfo else newest.replace(tzinfo=timezone.utc)
