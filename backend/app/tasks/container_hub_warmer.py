"""Keep each published collection hub built ahead of its expiry. #9982.

SHIP: a reader who opens the NFL Week 4 collection sees the games right away,
including the first reader after a quiet spell. (Pillar: DISCOVER.)

## Why the request-path cache was not enough

``GET /api/containers/{slug}`` caches its body per (slug, revision) — fresh 60 s,
served stale to 300 s (30 s / 60 s while a game is live), see
``app.utils.container_read_cache``. Production 2026-10-02 00:3xZ, Week 4
(revision 34, 3,447 members): the first read **4.50 s** to first byte, the next
two 0.53 / 0.52 s. Week 4 went from revision 2 to 34 in ~19 h, so it is
republished about every 35 minutes, and each republish is a new key. A reader
who arrives more than five minutes after the last one, or after a republish,
pays the whole build — on Alex's iPhone (build 34) "very slow to open".

## What a pass does

For up to :data:`MAX_HUBS` published hubs from Browse, read the current
revision and rebuild the default response only when a reader could soon miss
the shared Redis entry. The NFL seats go to the most recent available weeks,
and warm the compact page that the normal reader opens:

* no entry for the current revision (never built, expired, or republished), or
* the entry is past ``fresh_until`` AND has under :data:`REFRESH_AHEAD_S` of
  servable life left.

A hub a reader rebuilt in the last fresh window is skipped, so with readers
present this adds nothing; the cost lands while the site is idle. The body is
built by the route's own builder and stored under the route's own key and
envelope — the hub a reader sees is byte-for-byte what the route would build.

Cadence: the beat fires every :data:`BEAT_PERIOD_S`. An idle non-live hub
(300 s of servable life) is rebuilt when under 150 s remain, so about every
2.5-3 minutes, never lapsing while passes arrive inside 150 s. A live hub's 60 s
life is shorter than one beat period, so a quiet live hub can still lapse between
passes; on live days readers keep it warm, and this does not try to.

The queue is ``realtime`` because the argument above needs passes ON TIME.
The first version ran on ``background``, which delivers late (LAT-P112: p50
138-152 s against a declared 120 s, worst ~2,500 s; ``realtime`` held 40 s
against 40 s, max 54 s). Its production after-check (2026-10-02 08:28-08:56Z)
saw passes stop from 08:49:37 to 08:53:46Z, longer than the 300 s life, and 2 of
3 first reads after a quiet spell were a 4.4 s ``miss``. On ``realtime`` the
pass is bounded instead: it starts no build after :data:`PASS_BUDGET_S`, so it
holds a slot beside the live price poll for one budget plus one build at most.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
from typing import Optional

from app.utils.container_nfl_leaders import compose_week_leader_card
from app.utils.container_nfl_leaders_cache import (
    WEEK_LEADERS_DISCOVER_KEY,
    WEEK_PROP_LEADERS_KIND,
    WeekLeaders,
    decode_week_leaders,
    week_game_ids,
    week_leaders_key,
    week_prop_leaders_licensed,
)
from app.utils.container_presentation import (
    EDITION_NFL_WEEK,
    container_destination,
    edition_for_slug,
)
from app.utils.container_read_cache import CachedRead, decode_entry, encode_entry
from app.utils.grouping_licence_registry import record_runtime_kind_suspension
from app.utils.nfl_week_identity import STAGE_POSTSEASON, STAGE_PRESEASON, STAGE_REGULAR

logger = logging.getLogger(__name__)

#: The beat's fire period (seconds). Mirrored by the beat entry; the wiring test
#: asserts the two agree.
BEAT_PERIOD_S = 60

#: Rebuild a stale entry with less servable life than this left. Must exceed
#: the beat period, or an idle hub lapses between two on-time passes.
REFRESH_AHEAD_S = 150

#: How many hubs a pass may build. The route's process-local tier holds 4.
MAX_HUBS = 4

#: Stop starting builds after this many seconds of a pass (one Week 4 build is
#: ~4-5 s; the task's soft limit is well above this). 15, not the 40 it was on
#: ``background``: the pass now shares ``realtime``'s four slots with the live
#: price poll, so a pass holds one for at most this plus one build. A hub this
#: cuts off is reached 60 s later, when the hubs ahead of it take the skip path.
PASS_BUDGET_S = 15.0


def container_hub_warmer_enabled() -> bool:
    """Kill switch, read at call time; ON unless set to ``false``."""
    return os.getenv("CONTAINER_HUB_WARMER_ENABLED", "true").strip().lower() != "false"


def needs_rebuild(entry: Optional[CachedRead], now: float) -> bool:
    """Would a reader soon pay the build for this key? Pure."""
    if entry is None or not entry.is_servable(now):
        return True
    if entry.is_fresh(now):
        return False
    return entry.stale_until - now < REFRESH_AHEAD_S


def _read_shared(client, key: str) -> Optional[CachedRead]:
    """The route's shared-tier entry for ``key``, or None. Fails open."""
    try:
        return decode_entry(client.get(key))
    except Exception:  # noqa: BLE001 — unreadable means "build it"
        logger.debug("container hub warmer: shared read failed", exc_info=True)
        return None


def _write_shared(client, key: str, entry: CachedRead) -> None:
    """Store ``entry`` exactly as the route's ``_publish_shared`` does.

    The SYNC client (``get_redis_client``, bounded): the route's process-shared
    async client is bound to the event loop that created it, and a worker runs
    each pass on its own loop, so reusing it would fail open on every pass after
    the first and the warmer would silently store nothing.
    """
    ttl = max(1, int(math.ceil(entry.stale_until - time.time())))
    client.set(key, encode_entry(entry), ex=ttl)


def _reader_hubs(collections: list[dict]) -> list[tuple[str, bool]]:
    """Give the existing NFL slots to recent weeks, even without window dates."""
    candidates = []
    nfl_weeks = []
    stage_order = {STAGE_REGULAR: 1, STAGE_POSTSEASON: 2}
    for collection in collections:
        slug = collection.get("slug")
        if not slug:
            continue
        edition = edition_for_slug(slug) or {}
        compact = edition.get("kind") == EDITION_NFL_WEEK
        candidates.append((slug, compact))
        if compact:
            nfl_weeks.append((edition["season"], stage_order.get(edition["stage"], 0), edition["week"], slug))
    selected = candidates[:MAX_HUBS]
    if len(selected) == len(candidates):
        return selected
    latest_weeks = iter(sorted(nfl_weeks, reverse=True))
    return [(next(latest_weeks)[-1], True) if compact else (slug, False) for slug, compact in selected]


def _discover_week_slug(collections: list[dict]) -> str | None:
    # Browse already derives each week's status from its scheduled games.
    # Prefer the in-progress week, otherwise the next one in the league's order.
    stage_order = {STAGE_PRESEASON: 0, STAGE_REGULAR: 1, STAGE_POSTSEASON: 2}
    choices = []
    for card in collections:
        slug, status = card.get("slug"), card.get("status")
        edition = edition_for_slug(slug) or {}
        if edition.get("kind") == EDITION_NFL_WEEK and status in ("live", "scheduled"):
            choices.append((
                -edition["season"], status != "live", stage_order[edition["stage"]],
                edition["week"], slug,
            ))
    return min(choices)[-1] if choices else None


async def _publish_discover_week_card(
    client, published, leaders: WeekLeaders | None
) -> bool:
    """Return whether writing a prepared Discover card failed."""
    from app.utils.grouping_licences import detect_served_card_violation

    now = time.time()
    card = (
        compose_week_leader_card(
            published.slug,
            published.revision,
            leaders,
            destination_href=container_destination(published.slug)["web"],
            now=now,
        )
        if leaders is not None
        else None
    )
    if card is not None:
        violation = detect_served_card_violation(card)
        if violation is not None:
            wrong_slug, reason = violation
            record_runtime_kind_suspension(
                WEEK_PROP_LEADERS_KIND, wrong_card_slug=wrong_slug, reason=reason,
            )
            card = None
    ttl = max(1, math.ceil(leaders.valid_until - now)) if card is not None else 1
    try:
        async with asyncio.timeout(0.1):
            saved = await asyncio.to_thread(
                client.set, WEEK_LEADERS_DISCOVER_KEY, json.dumps(card), ex=ttl,
            )
        if saved is False:
            raise RuntimeError("Redis refused the week leader Discover card")
    except Exception:
        logger.debug("Week prop leaders Discover cache write failed", exc_info=True)
        if card is not None:
            logger.warning(
                "NFL week leaders Discover publish failed for %s: "
                "discover_cache_write_failed",
                published.slug,
            )
            return True
    return False


def _week_snapshot_result(
    snapshot: WeekLeaders | None, missing_reason: str
) -> tuple[WeekLeaders | None, str | None]:
    """A completed evaluation with omitted lists is a prepared snapshot."""
    if snapshot is None or snapshot.summary["status"] == "unavailable":
        return snapshot, missing_reason
    return snapshot, None


async def _warm_week_leaders(
    client, published, remaining_s: float
) -> tuple[WeekLeaders | None, str | None]:
    from app.tasks.container_week_leaders import prepare_week_leaders

    game_ids = week_game_ids(published.members, published.container_id)
    if not game_ids:
        return None, None
    if remaining_s <= 0:
        return None, "pass_budget_exhausted"
    key = week_leaders_key(published.slug, published.revision)
    started = time.monotonic()
    try:
        async with asyncio.timeout(min(0.1, remaining_s)):
            raw = await asyncio.to_thread(client.get, key)
    except Exception:
        logger.debug("NFL week leader snapshot cache read failed", exc_info=True)
        return None, "snapshot_read_failed"
    now = time.time()
    current = decode_week_leaders(raw, now)
    if current is not None and current.valid_until - now > BEAT_PERIOD_S:
        return _week_snapshot_result(current, "game_inputs_unavailable")

    # Leave space for the cache write. The per-game read owns its earlier
    # deadline so it can return games that finished while another timed out.
    budget_s = remaining_s - (time.monotonic() - started) - 0.1
    if budget_s <= 0:
        return _week_snapshot_result(current, "pass_budget_exhausted")
    try:
        fresh = await prepare_week_leaders(game_ids, client, budget_s=budget_s)
    except Exception:
        logger.debug("NFL week leader snapshot build failed", exc_info=True)
        fallback = (
            current
            if current is not None and current.valid_until > time.time()
            else None
        )
        return _week_snapshot_result(fallback, "snapshot_build_failed")
    now = time.time()
    if (
        fresh.summary["status"] == "unavailable"
        and current is not None
        and current.valid_until > now
    ):
        return _week_snapshot_result(current, "game_inputs_unavailable")
    ttl = math.ceil(fresh.valid_until - now)
    if ttl <= 0:
        return None, "snapshot_expired"
    try:
        async with asyncio.timeout(0.1):
            saved = await asyncio.to_thread(client.set, key, fresh.encode(), ex=ttl)
        if saved is False:
            raise RuntimeError("Redis refused the week leader snapshot")
    except Exception:
        logger.debug("NFL week leader snapshot cache write failed", exc_info=True)
        fallback = (
            current
            if current is not None and current.valid_until > time.time()
            else None
        )
        return _week_snapshot_result(fallback, "snapshot_write_failed")
    return _week_snapshot_result(fresh, "game_inputs_unavailable")


async def _warm_container_hubs() -> dict:
    """One pass. Returns a summary whose ``status`` is ``ok`` unless a build failed."""
    from app.routes.containers import _build_entry, _prepare_week_market_preview
    from app.tasks.redis_state import get_redis_client
    from app.services.container_discovery import MAX_COLLECTIONS, discover_collections
    from app.services.database import async_session_maker
    from app.utils.container_corrections import READ_EMPTY, READ_PUBLISHED, read_published
    from app.utils.container_read_cache import (
        CONTAINER_READ_FRESH_TTL_LIVE_SECONDS,
        container_read_cache_enabled,
        container_read_cache_key,
    )
    from app.utils.container_week_preview import prepared_week_preview_key

    summary: dict = {
        "status": "ok",
        "hubs": 0,
        "built": [],
        "skipped": [],
        "failed": [],
        "week_leaders_missing": 0,
    }
    if not container_hub_warmer_enabled() or not container_read_cache_enabled():
        summary["status"] = "disabled"
        return summary

    started = time.monotonic()
    client = get_redis_client()
    async with async_session_maker() as session:
        read = await discover_collections(session, limit=MAX_COLLECTIONS)
    collections = [card for card in read.collections if isinstance(card, dict)]
    candidates = _reader_hubs(collections)
    leaders_licensed = week_prop_leaders_licensed()
    discover_week = _discover_week_slug(collections) if leaders_licensed else None
    if discover_week is not None:
        preferred = (discover_week, True)
        if preferred not in candidates and len(candidates) >= MAX_HUBS:
            replace_index = max(
                (i for i, (_slug, compact) in enumerate(candidates) if compact),
                default=len(candidates) - 1,
            )
            candidates.pop(replace_index)
        candidates = [preferred, *(candidate for candidate in candidates if candidate != preferred)]
    summary["hubs"] = len(candidates)
    leader_results: dict[str, tuple[WeekLeaders | None, str | None]] = {}
    discover_write_failed = False

    for slug, compact in candidates:
        if time.monotonic() - started > PASS_BUDGET_S:
            summary["status"] = "partial"
            break
        try:
            async with async_session_maker() as session:
                published = await read_published(session, slug, include_headers=True)
                if published.state not in (READ_PUBLISHED, READ_EMPTY):
                    summary["skipped"].append(slug)
                    continue
                # The reader opens the compact NFL week. A full inventory has
                # a separate key and does not warm that page.
                key = container_read_cache_key(slug, published.revision, True, compact)
                week_leaders = None
                remaining_s = PASS_BUDGET_S - (time.monotonic() - started)
                if leaders_licensed and compact:
                    week_leaders, reason = await _warm_week_leaders(
                        client, published, remaining_s
                    )
                    if week_leaders is not None or reason is not None:
                        leader_results[slug] = (week_leaders, reason)
                    if (
                        slug == discover_week
                        and remaining_s > 0
                        and reason != "pass_budget_exhausted"
                    ):
                        discover_write_failed = await _publish_discover_week_card(
                            client, published, week_leaders
                        )
                if not needs_rebuild(_read_shared(client, key), time.time()):
                    summary["skipped"].append(slug)
                    continue
                preview = await _prepare_week_market_preview(session, published) if compact else None
                build_options = {"week_leaders": week_leaders} if week_leaders is not None else {}
                if preview is None:
                    fresh = await _build_entry(
                        session, published, True, compact=compact, **build_options,
                    )
                else:
                    # Publish the few IDs and counts before card hydration. A
                    # concurrent reader missing the body can reuse this work.
                    ttl = int(CONTAINER_READ_FRESH_TTL_LIVE_SECONDS - (time.time() - preview.observed_at))
                    if ttl > 0:
                        try:
                            client.set(prepared_week_preview_key(key), preview.encode(), ex=ttl)
                        except Exception:  # noqa: BLE001 — the warm body can still be built
                            logger.debug("NFL week: prepared preview write failed", exc_info=True)
                    fresh = await _build_entry(
                        session, published, True, compact=True,
                        prepared_preview=preview, **build_options,
                    )
            _write_shared(client, key, fresh)
            summary["built"].append(slug)
        except Exception:  # noqa: BLE001 — one hub never stops the others
            logger.warning("container hub warmer: build failed for %s", slug, exc_info=True)
            summary["failed"].append(slug)
            summary["status"] = "partial"
    finished_at = time.time()
    for slug, (snapshot, reason) in leader_results.items():
        if (
            reason is None
            and snapshot is not None
            and snapshot.valid_until <= finished_at
        ):
            reason = "snapshot_expired"
        if reason is not None:
            summary["week_leaders_missing"] += 1
            logger.warning("NFL week leaders unavailable for %s: %s", slug, reason)
    summary["elapsed_s"] = round(time.monotonic() - started, 2)
    if leaders_licensed:
        logger.info(
            "Container hub warmer finished with week_leaders_missing=%d "
            "week_leaders_discover_write_failures=%d",
            summary["week_leaders_missing"],
            discover_write_failed,
        )
    return summary
