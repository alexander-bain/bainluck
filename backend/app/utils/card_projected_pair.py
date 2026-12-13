"""#11295 — the sportsbooks' projected final on list cards, read once per page.

`/api/events/{id}` and `/api/events/search` serve `current_odds.projected_home_score`
/ `projected_away_score`: the mean of each sportsbook's spread-and-total pair over
the latest row per book, after the stale-book filter and with reversed books left
out. Measured by UX on 2026-10-19 22:24Z, event 14780563 (49ers v Commanders,
before kickoff): 29.6 / 22.3 from 21 sportsbooks on detail and search, while
`/api/feed` and `/api/leagues/{sport}` `upcoming_games` served probabilities
only. The shared card already prints a pair when it is present, so Sports,
Discover and the league rail showed no projected final for a game whose own page
had one.

Neither list route read the snapshot rows at all; their `current_odds` is the
blend and nothing else. So this is one batched read of the SAME statement the
search and list routes use (`latest_odds_per_bookmaker_query`), sized to the cards
actually being served, then the SAME three steps `get_event` runs, in its order:
`filter_stale_bookmaker_snapshots` → `detect_reversed_bookmakers` →
`aggregate_bookmaker_odds`. No second formula and no per-card read.

What a card may carry is narrower than what detail serves, on purpose:

* **Scheduled or live only.** A finished game's latest pair is the last in-game
  reading, not a pregame forecast (that baseline is #11296, separate).
* **Live needs live evidence.** On a live game the stale filter falls back to
  every book when no book has quoted since the start, so detail can serve the
  pregame pair under a live game. A card withholds it: every row the pair came
  from must have been confirmed at or after `commence_time` — the filter's own
  test, not a new cutoff.
* **A real pair.** Both halves present, finite and not below zero. Never one
  half, never a complement.
* **A sport whose pair is a final score.** American football, basketball and
  soccer only — UX's table in `frontend/lib/projectedFinalPair.ts`. The writer's
  `sportsbook_spread_is_a_margin` is wider (everything but baseball and fights)
  and is NOT the gate here: a puck line is pinned at ±1.5 (NHL 15333056 and
  15332424 both "4 – 3" whatever the price; AHL 15327140 "0.0 – 1.5") and a
  tennis pair is games under a sets scoreboard (15326853 "11.2 – 11.3" over
  0 – 2). The shared gate stays as it is; the writer and the web read it.

The read is optional, so it carries its own server-side bound
(`read_card_projected_pairs_bounded`): a slow read costs the cards their pair,
never the events stage that already scored them.

The pair travels with `projection_captured_at`, which is detail's
`current_odds.captured_at` (the newest row the consensus read). It has its own name
because the card's `current_odds` probability is the blend, and a bare
`captured_at` there would date the wrong number (#7221).

── #2920: THE IN-PLAY PAIR, MARKED (`current_odds.live_projection`) ────────────

A bare live pair says nothing about which reading it is. Detail and search serve
`current_odds.projected_*` through the stale filter's fall-back-to-all, so on a
live game they can hold the pregame pair, and their `captured_at` is the newest
`captured_at`, not the effective time this module's live gate reads. A client
therefore cannot tell an in-play pair from a pregame one. UX's card and the event
page print a live projected final only from one marked object, served the same
way on all four routes (`/api/events/{id}`, `/api/events/search`, `/api/feed`,
`/api/leagues/{sport}`) so the card never leads the page:

* **The same admission as the card pair, then narrower.** Served `live`, a
  supported sport, and every row the filter kept confirmed at or after
  `commence_time`: the gate above, unchanged. On top of that, the start must be
  one a schedule published and not a placeholder (#11296's `pregame_boundary`).
  A market close or ticker date in `commence_time` (gotcha #14) could otherwise
  pass a pregame reading off as in-play.
* **A pair is one book's pair.** Of the rows the card consensus reads (reversed
  books already out), only those whose projected pair solves their own spread
  and total and does not crown their own moneyline underdog contribute
  (#11296's `_own_pair`). The object's pair is the mean over exactly those
  rows, and so are its count and both stamps. No input outside that set reaches
  it.
* **Stamps from the rows.** `earliest_confirmed_at` is the oldest effective
  time (`valid_until`, else `captured_at`) among the contributors, and it is
  never before `boundary_at`. `latest_captured_at` is their newest `captured_at`.
* **Soccer is regulation only.** Its lines settle on 90 minutes, so the object is
  served only while the stored `period` says regulation is being played: a half,
  halftime, or a minute up to 90 (stoppage only after 45 or 90). Extra time,
  penalties, a missing period and any spelling not on that list are withheld.
  `soccer_regulation_in_play` is the rule.

Nothing here is a new read or a new formula: the four routes hand in the rows
they already hold.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import math
import os
import re
import threading
import time
from collections import OrderedDict, defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Iterable, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.aggregation import sportsbooks_sitting_out_live_blend

from app.utils.live_line_clock import stored_state_clock
from app.utils.odds_filtering import _effective_time, filter_stale_bookmaker_snapshots
from app.utils.odds_math import aggregate_bookmaker_odds, detect_reversed_bookmakers
from app.utils.pregame_projection import (
    BASIS_CONSENSUS_SPREAD_TOTAL,
    SOURCE_SPORTSBOOKS,
    _loaded,
    _own_pair,
    _utc,
    pregame_boundary,
    projection_format,
)

logger = logging.getLogger(__name__)

#: Served statuses a card may carry a projected pair on.
CARD_PROJECTION_STATUSES = frozenset({"scheduled", "live"})

#: #2920 — the marked in-play pair's key inside `current_odds`, and its labels.
LIVE_PROJECTION_KEY = "live_projection"
KIND_IN_PLAY = "in_play"
BOUNDARY_COMMENCE_TIME = "commence_time"

#: The keys this module adds to a card's `current_odds`. Additive only.
CARD_PROJECTION_KEYS = (
    "projected_home_score",
    "projected_away_score",
    "projection_captured_at",
    # #12595: a scheduled card's pair count and, when absent, why.
    "projection_bookmaker_count",
    "projection_unavailable",
    LIVE_PROJECTION_KEY,
)

#: Soccer `period` values that name a phase of regulation outright. Written by
#: ESPN's `status.type.detail` (`Halftime`) and StatPal's live status (`HT`);
#: compared lower-cased and exact.
_SOCCER_REGULATION_PHASES = frozenset(
    {"1st half", "2nd half", "first half", "second half", "1h", "2h",
     "ht", "halftime", "half time", "half-time"}
)
#: A match minute with optional stoppage: ESPN `67'` / `90'+3'`, StatPal `67` /
#: `90+3` (`StatPalAPI._SOCCER_MINUTE`).
_SOCCER_MINUTE = re.compile(r"^(\d{1,3})'?(?:\s*\+\s*(\d{1,2})'?)?$")

#: Sport-key prefixes whose sportsbook pair is a final score in the scoreboard's
#: unit. UX's exact table (`frontend/lib/projectedFinalPair.ts`
#: `PROJECTED_FINAL_FORMATS`); everything else, undeclared keys included, is no.
CARD_PROJECTION_SPORT_PREFIXES = ("americanfootball_", "basketball_", "soccer_")

#: The pair read's own server-side bound (`statement_timeout`). A ceiling, not a
#: target: no plan or timing exists at hundreds of ids, and a read that hits it
#: serves the cards with no pair.
CARD_PROJECTION_READ_CAP_MS = 1500
#: Kept back from the request budget that remains, so the statement's cancel and
#: the savepoint rollback finish before the events-stage deadline would fire.
CARD_PROJECTION_DEADLINE_MARGIN_MS = 500
#: Below this, the read is not started at all.
CARD_PROJECTION_MIN_READ_MS = 50
#: Chunk size for uncached card projected-pair reads so one cold build never sends
#: 100-200 IDs into one `latest_odds_per_bookmaker_query` savepoint and lose all progress
#: to `statement_timeout`.
CARD_PROJECTION_BATCH_SIZE = 25


def card_projection_wanted(
    served_status: Optional[str], sport_key: Optional[str]
) -> bool:
    """True when a card in this state and sport could carry a pair at all.

    Decides which ids are read, so a finished game or a sport whose pair is not
    a final score costs nothing.
    """
    return (
        served_status in CARD_PROJECTION_STATUSES
        and isinstance(sport_key, str)
        and sport_key.startswith(CARD_PROJECTION_SPORT_PREFIXES)
    )


def soccer_regulation_in_play(period: Optional[str]) -> bool:
    """True only when ``period`` positively says regulation is being played.

    A half, halftime, a minute from 0 to 90, or stoppage after 45 or 90. A
    minute past 90 with no stoppage mark is extra time. Anything unlisted,
    including an empty period, is False: a soccer pair settles on 90 minutes.
    """
    text = str(period or "").strip().lower()
    if text in _SOCCER_REGULATION_PHASES:
        return True
    match = _SOCCER_MINUTE.match(text)
    if match is None:
        return False
    minute = int(match.group(1))
    if match.group(2) is not None:
        return minute in (45, 90)
    return minute <= 90


def card_projection_card(
    event: Any,
    *,
    served_status: Optional[str],
    sport_key: Optional[str],
    blend_view: Any = None,
) -> dict:
    """The inputs one card's pair is decided on, read from its row before any read.

    ``live_boundary_at`` is the row's start when a schedule published it and it
    is not a placeholder (`pregame_boundary`), else None. ``period`` is the
    stored phase. Both read already-loaded state only (gotcha #42).
    """
    boundary_at, _reason = pregame_boundary(event)
    sources_snapshot = (
        blend_view
        if blend_view is not None
        else SimpleNamespace(
            status=_loaded(event, "status"),
            win_probability_sources=_loaded(event, "win_probability_sources"),
            commence_time=_loaded(event, "commence_time"),
            commence_time_source=_loaded(event, "commence_time_source"),
            event_tags=_loaded(event, "event_tags"),
        )
    )
    return {
        "id": event.id,
        "stored_status": event.status,
        "served_status": served_status,
        "commence_time": event.commence_time,
        "sport_key": sport_key,
        "live_boundary_at": boundary_at,
        "period": _loaded(event, "period"),
        # #12938: the live clock the odds job stored; already-loaded state only.
        "state_changed_at": (
            stored_state_clock(_loaded(event, "win_probability_sources"))
            if event.status == "live" else None
        ),
        "books_sit_out": sportsbooks_sitting_out_live_blend(
            sources_snapshot, served_status
        ),
    }


def card_projection_read_timeout_ms(remaining_s: Optional[float]) -> int:
    """The pair read's `statement_timeout` in whole ms, or 0 for "do not read".

    ``remaining_s`` is the request budget left (None when the caller has no
    request budget, e.g. the price refresh): the bound is the cap, or what is
    left less the margin when that is smaller.
    """
    bound = CARD_PROJECTION_READ_CAP_MS
    if remaining_s is not None:
        bound = min(bound, int(remaining_s * 1000) - CARD_PROJECTION_DEADLINE_MARGIN_MS)
    return bound if bound >= CARD_PROJECTION_MIN_READ_MS else 0


def _score(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def card_projected_pair(
    snapshots: list,
    *,
    stored_status: Optional[str],
    served_status: Optional[str],
    commence_time: Optional[datetime],
    sport_key: Optional[str],
    live_boundary_at: Optional[datetime] = None,
    period: Optional[str] = None,
    state_changed_at: Optional[datetime] = None,
    books_sit_out: bool = False,
) -> Optional[dict]:
    """The card's projected pair from one event's latest row per sportsbook, or None.

    ``snapshots`` is exactly what `latest_odds_per_bookmaker_query` returns for
    the event. ``stored_status`` drives the stale filter, as on detail;
    ``served_status`` is the status the card prints and decides admission.
    ``live_boundary_at`` and ``period`` (`card_projection_card`) decide the
    marked in-play object on a live card; without them it is not served.
    ``state_changed_at`` (#12938, the clock the odds job stored; `live_line_clock`) is a live
    game's clock: given, only current lines project, and none current means no
    pair. Absent, the pair is built as before. ``books_sit_out`` (Call 298)
    withholds the live projection while Decision 763: A drops sportsbooks.
    """
    if books_sit_out or not snapshots or not card_projection_wanted(served_status, sport_key):
        return None

    filtered = filter_stale_bookmaker_snapshots(
        snapshots, event_status=stored_status, commence_time=commence_time
    )
    if filtered and stored_status == "live" and state_changed_at is not None:
        from app.utils.live_line_clock import current_lines

        filtered = current_lines(
            filtered, now=datetime.now(timezone.utc), state_changed_at=state_changed_at
        )
    if not filtered:
        return None

    if served_status == "live":
        if commence_time is None:
            return None
        if any(_effective_time(s) < commence_time for s in filtered):
            return None

    reversed_books = detect_reversed_bookmakers(filtered)
    agg_snapshots = [s for s in filtered if s.bookmaker not in reversed_books]
    if not agg_snapshots:
        agg_snapshots = filtered
    aggregated = aggregate_bookmaker_odds(agg_snapshots)

    home = _score(aggregated.get("projected_home_score"))
    away = _score(aggregated.get("projected_away_score"))
    if home is None or away is None:
        return None

    pair = {
        "projected_home_score": home,
        "projected_away_score": away,
        "projection_captured_at": max(s.captured_at for s in filtered).isoformat(),
    }
    if served_status == "live":
        live = _live_projection(
            agg_snapshots,
            commence_time=commence_time,
            boundary_at=live_boundary_at,
            sport_key=sport_key,
            period=period,
        )
        if live is not None:
            pair[LIVE_PROJECTION_KEY] = live
    return pair


def _live_projection(
    agg_snapshots: list,
    *,
    commence_time: datetime,
    boundary_at: Optional[datetime],
    sport_key: Optional[str],
    period: Optional[str],
) -> Optional[dict]:
    """The marked in-play object over the card consensus's own rows, or None.

    Called only once the live gate has passed: every row in ``agg_snapshots``
    was confirmed at or after ``commence_time``.
    """
    fmt = projection_format(sport_key)
    boundary = _utc(boundary_at)
    if fmt is None or boundary is None or boundary != _utc(commence_time):
        return None
    unit, basis_period = fmt
    if basis_period == "regulation" and not soccer_regulation_in_play(period):
        return None

    contributors = []
    for snap in agg_snapshots:
        own = _own_pair(snap)
        if own is not None:
            contributors.append((snap, own))
    if not contributors:
        return None
    aggregated = aggregate_bookmaker_odds(
        [
            {"projected_home_score": h, "projected_away_score": a}
            for _, (h, a) in contributors
        ]
    )
    home = _score(aggregated.get("projected_home_score"))
    away = _score(aggregated.get("projected_away_score"))
    if home is None or away is None:
        return None
    earliest = min(_utc(_effective_time(s)) for s, _ in contributors)
    if earliest < boundary:
        return None
    return {
        "projected_home_score": home,
        "projected_away_score": away,
        "kind": KIND_IN_PLAY,
        "boundary": BOUNDARY_COMMENCE_TIME,
        "boundary_at": boundary.isoformat(),
        "earliest_confirmed_at": earliest.isoformat(),
        "latest_captured_at": max(_utc(s.captured_at) for s, _ in contributors).isoformat(),
        "source": SOURCE_SPORTSBOOKS,
        "basis": BASIS_CONSENSUS_SPREAD_TOTAL,
        "bookmaker_count": len(contributors),
        "unit": unit,
        "period": basis_period,
    }


def event_live_projection(
    snapshots: list,
    event: Any,
    *,
    served_status: Optional[str],
    sport_key: Optional[str],
    blend_view: Any = None,
) -> Optional[dict]:
    """The marked in-play object for one event from the rows a route already holds.

    For `/api/events/{id}` and `/api/events/search`, which read each book's
    latest row themselves. The admission is the cards' (`card_projected_pair`),
    so all four routes answer one game the same way.

    ``snapshots`` are the event's OWN rows (`own_event_rows`), never a folded
    set: the cards read one id, so a page reading its twins too would print a
    second final from a different set of sportsbooks.
    """
    # Only a game served `live` can carry the key: skip the card pair entirely
    # on every other status rather than compute it and throw it away.
    if served_status != "live":
        return None
    card = card_projection_card(
        event,
        served_status=served_status,
        sport_key=sport_key,
        blend_view=blend_view,
    )
    pair = card_projected_pair(
        list(snapshots or ()),
        stored_status=card["stored_status"],
        served_status=served_status,
        commence_time=card["commence_time"],
        sport_key=sport_key,
        live_boundary_at=card["live_boundary_at"],
        period=card["period"],
        state_changed_at=card["state_changed_at"],
        books_sit_out=card["books_sit_out"],
    )
    return pair.get(LIVE_PROJECTION_KEY) if pair else None


def withhold_live_projected_score(current_odds: Optional[dict]) -> None:
    """Clear sportsbook projected score fields when 763: A drops books (Call 298)."""
    if not isinstance(current_odds, dict):
        return
    current_odds["projected_home_score"] = None
    current_odds["projected_away_score"] = None
    current_odds.pop(LIVE_PROJECTION_KEY, None)


def own_event_rows(snapshots: Iterable, event_id: int) -> list:
    """The rows of ``snapshots`` that belong to ``event_id`` itself.

    `latest_odds_per_bookmaker_query` returns one latest row per (event,
    sportsbook); filtered to one id this is exactly what the card read
    (`read_card_projected_pairs`) groups for that card. Detail reads its folded
    twins in the same statement for its own price table and blend; the marked
    pair must not (#2920 C1).
    """
    return [s for s in snapshots if s.event_id == event_id]


def attach_card_projected_pair(
    current_odds: Optional[dict], pair: Optional[dict]
) -> None:
    """Add ``pair`` to a card's existing ``current_odds``. Mutates in place.

    Only an existing ``current_odds`` gains the keys: a card with no probability
    has no `current_odds` to extend, and creating one here would hand the client
    an object with no probability in it. Existing keys are never overwritten,
    and a None value is no key at all (#2920: detail and search hand in
    ``{LIVE_PROJECTION_KEY: None}`` on every game the object is withheld from).
    """
    if not isinstance(current_odds, dict) or not pair:
        return
    for key in CARD_PROJECTION_KEYS:
        if pair.get(key) is not None and key not in current_odds:
            current_odds[key] = pair[key]


def scheduled_card_pair(latest_rows: Iterable[Any], recent_rows: Iterable[Any], *, now: datetime) -> Optional[dict]:
    """#12595: a scheduled card's pair from its line readings, or the reason it has none."""
    from app.utils.recent_line_readings import projection_from_rows

    projection = projection_from_rows(latest_rows, recent_rows, now=now)
    home = _score(projection.get("projected_home_score"))
    away = _score(projection.get("projected_away_score"))
    if home is None or away is None:
        reason = projection.get("projection_unavailable")
        return {"projection_unavailable": reason} if reason else None
    return {
        "projected_home_score": home,
        "projected_away_score": away,
        "projection_captured_at": projection["projection_captured_at"],
        "projection_bookmaker_count": projection["projection_bookmaker_count"],
    }


# ── #11931: Per-event L1 + Redis L2 cache for scheduled card projected pairs ──
#
# Scheduled games' projected pairs come from sportsbook lines within the 90-min
# `PROJECTION_LINES_BOUND`, polled every 2–60 min. Previously every unwarmed
# feed/sport/league build re-ran `latest_odds_per_bookmaker_query` +
# `read_recent_lines` over all 50–100 scheduled cards and hit the 1,500 ms cap
# on `/api/feed?mode=sports&sport=football`.
#
# Live cards (`stored_status == "live"` or `served_status == "live"`) NEVER use
# this cache — they always read fresh from Postgres. Because both statuses are
# checked in `_scheduled_card_cache_key`, a `scheduled -> live` transition
# bypasses the cache immediately. Transient `read_failed` answers and per-event
# computation errors are never cached.

CARD_PROJECTION_CACHE_ENV = "CARD_PROJECTION_CACHE_ENABLED"
CARD_PROJECTION_CACHE_SHARED_ENV = "CARD_PROJECTION_CACHE_SHARED_ENABLED"
CARD_PROJECTION_CACHE_TTL_SECONDS = 180
_CARD_CACHE_L1_MAX_ENTRIES = 2048
_CARD_CACHE_L2_PREFIX = "card_proj:v1"
_CARD_CACHE_ABSENT = {"_absent": True}

_card_l1_lock = threading.Lock()
_card_l1_cache: OrderedDict[tuple[int, str, str, str], tuple[float, dict]] = OrderedDict()


def clear_card_projection_cache() -> None:
    """Clear the process-local scheduled card projected-pair cache (tests)."""
    with _card_l1_lock:
        _card_l1_cache.clear()


def card_projection_cache_enabled() -> bool:
    """Rollback switch for scheduled card projected-pair caching. Defaults ON."""
    raw = os.environ.get(CARD_PROJECTION_CACHE_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def card_projection_cache_shared_enabled() -> bool:
    """Rollback switch for the Redis L2 tier. Defaults ON."""
    raw = os.environ.get(CARD_PROJECTION_CACHE_SHARED_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _scheduled_card_cache_key(card: dict) -> Optional[tuple[int, str, str, str]]:
    """Cache key for a scheduled card, or None for live / non-cacheable cards."""
    stored = card.get("stored_status")
    served = card.get("served_status")
    if stored != "scheduled" or served != "scheduled":
        return None
    event_id = card.get("id")
    sport_key = card.get("sport_key")
    if type(event_id) is not int or not isinstance(sport_key, str) or not sport_key:
        return None
    return (event_id, stored, served, sport_key)


def _card_l1_get(key: tuple[int, str, str, str]) -> Optional[dict]:
    now_mono = time.monotonic()
    with _card_l1_lock:
        entry = _card_l1_cache.get(key)
        if entry is None:
            return None
        expires_at, payload = entry
        if now_mono >= expires_at:
            _card_l1_cache.pop(key, None)
            return None
        _card_l1_cache.move_to_end(key)
        return copy.deepcopy(payload)


def _card_l1_put(key: tuple[int, str, str, str], payload: dict) -> None:
    expires_at = time.monotonic() + CARD_PROJECTION_CACHE_TTL_SECONDS
    stored = copy.deepcopy(payload)
    with _card_l1_lock:
        _card_l1_cache[key] = (expires_at, stored)
        _card_l1_cache.move_to_end(key)
        while len(_card_l1_cache) > _CARD_CACHE_L1_MAX_ENTRIES:
            _card_l1_cache.popitem(last=False)


def _card_l2_redis_key(key: tuple[int, str, str, str]) -> str:
    event_id, stored, served, sport_key = key
    return f"{_CARD_CACHE_L2_PREFIX}:{event_id}:{stored}:{served}:{sport_key}"


def _card_l2_redis_client():
    from app.tasks.redis_state import get_redis_client

    return get_redis_client(socket_timeout=0.5, fast_fail=True)


def _is_valid_cached_card_payload(parsed: Any) -> bool:
    if not isinstance(parsed, dict):
        return False
    if parsed == _CARD_CACHE_ABSENT:
        return True
    if parsed.get("projection_unavailable") == "read_failed":
        return False
    return any(k in parsed for k in CARD_PROJECTION_KEYS)


async def _card_l2_mget(
    keys: list[tuple[int, str, str, str]],
) -> dict[tuple[int, str, str, str], dict]:
    if not keys or not card_projection_cache_shared_enabled():
        return {}
    try:
        client = _card_l2_redis_client()
        if client is None:
            return {}
        redis_keys = [_card_l2_redis_key(k) for k in keys]
        blobs = await asyncio.to_thread(client.mget, redis_keys)
    except Exception:
        logger.debug("card_projected_pair L2 mget skipped", exc_info=True)
        return {}

    hits: dict[tuple[int, str, str, str], dict] = {}
    for key, blob in zip(keys, blobs or []):
        if not blob:
            continue
        try:
            raw = blob.decode("utf-8") if isinstance(blob, (bytes, bytearray)) else str(blob)
            parsed = json.loads(raw)
            if _is_valid_cached_card_payload(parsed):
                hits[key] = parsed
        except Exception:
            logger.debug("card_projected_pair L2 decode skipped", exc_info=True)
    return hits


async def _card_l2_mset(items: list[tuple[tuple[int, str, str, str], dict]]) -> None:
    if not items or not card_projection_cache_shared_enabled():
        return
    try:
        client = _card_l2_redis_client()
        if client is None:
            return

        def _write() -> None:
            pipe = client.pipeline(transaction=False)
            for key, payload in items:
                pipe.set(
                    _card_l2_redis_key(key),
                    json.dumps(payload, separators=(",", ":")),
                    ex=CARD_PROJECTION_CACHE_TTL_SECONDS,
                )
            pipe.execute()

        await asyncio.to_thread(_write)
    except Exception:
        logger.debug("card_projected_pair L2 mset skipped", exc_info=True)


async def _resolve_cached_scheduled_cards(
    wanted: dict[int, dict],
) -> tuple[dict[int, dict], list[dict], dict[int, tuple[int, str, str, str]]]:
    """Split ``wanted`` into cached answers and cards that still need a DB read."""
    cached_pairs: dict[int, dict] = {}
    uncached_cards: list[dict] = []
    miss_keys: dict[int, tuple[int, str, str, str]] = {}
    l2_candidates: list[tuple[int, dict, tuple[int, str, str, str]]] = []

    for event_id, card in wanted.items():
        cache_key = _scheduled_card_cache_key(card)
        if cache_key is None:
            uncached_cards.append(card)
            continue
        hit = _card_l1_get(cache_key)
        if hit is not None:
            if hit != _CARD_CACHE_ABSENT:
                cached_pairs[event_id] = hit
        else:
            l2_candidates.append((event_id, card, cache_key))

    if l2_candidates:
        l2_hits = await _card_l2_mget([c[2] for c in l2_candidates])
        for event_id, card, cache_key in l2_candidates:
            hit = l2_hits.get(cache_key)
            if hit is not None:
                _card_l1_put(cache_key, hit)
                if hit != _CARD_CACHE_ABSENT:
                    cached_pairs[event_id] = copy.deepcopy(hit)
            else:
                uncached_cards.append(card)
                miss_keys[event_id] = cache_key

    return cached_pairs, uncached_cards, miss_keys


async def _store_cached_scheduled_cards(
    miss_keys: dict[int, tuple[int, str, str, str]],
    computed: dict[int, dict],
    *,
    skip_ids: set[int],
) -> None:
    if not miss_keys:
        return
    to_store: list[tuple[tuple[int, str, str, str], dict]] = []
    for event_id, cache_key in miss_keys.items():
        if event_id in skip_ids:
            continue
        pair = computed.get(event_id)
        if pair is None:
            payload = _CARD_CACHE_ABSENT
        elif pair.get("projection_unavailable") == "read_failed":
            continue
        else:
            payload = pair
        _card_l1_put(cache_key, payload)
        to_store.append((cache_key, payload))
    if to_store:
        await _card_l2_mset(to_store)


async def _read_card_projected_pairs_uncached(
    db: Any,
    wanted: dict[int, dict],
    *,
    preloaded_snapshots_by_event: dict[int, list] | None = None,
) -> tuple[dict[int, dict], set[int]]:
    """Run the DB reads for ``wanted`` and return ``(pairs, errored_ids)``."""
    from app.routes.events import latest_odds_per_bookmaker_query
    from app.utils import recent_line_readings as _rl

    by_event: dict[int, list] = defaultdict(list)
    missing_ids: list[int] = []
    if preloaded_snapshots_by_event is not None:
        for eid in sorted(wanted):
            if eid in preloaded_snapshots_by_event:
                snaps = preloaded_snapshots_by_event[eid]
                if snaps:
                    by_event[eid].extend(snaps)
            else:
                missing_ids.append(eid)
    else:
        missing_ids = sorted(wanted)

    if missing_ids:
        for snap in (
            (await db.execute(latest_odds_per_bookmaker_query(missing_ids)))
            .scalars()
            .all()
        ):
            by_event[snap.event_id].append(snap)

    # #12595: a scheduled card in scope takes its pair from recent line readings
    # (the same rule, the same function, as detail and search), so the card never
    # leads the page with a day-old pair.
    scheduled_ids = sorted(
        eid for eid, card in wanted.items()
        if eid in by_event and _rl.card_in_scope(card.get("stored_status"), card.get("sport_key"))
    )
    recent_by_event: dict[int, list] = {}
    recent_failed = False
    _now = _rl._utcnow()
    if scheduled_ids:
        try:
            recent_by_event = await _rl.read_recent_lines(
                db,
                _rl.books_needing_lines(
                    {eid: by_event[eid] for eid in scheduled_ids},
                    since=_now - _rl.PROJECTION_LINES_BOUND,
                ),
                now=_now,
                bounded=False,
            )
        except Exception:  # noqa: BLE001 — gotcha #42; withhold, don't serve an unknown age
            logger.exception("recent line readings failed for %d cards", len(scheduled_ids))
            recent_failed = True

    pairs: dict[int, dict] = {}
    errored_ids: set[int] = set()
    for event_id, snaps in by_event.items():
        card = wanted.get(event_id)
        if card is None:
            continue
        if event_id in scheduled_ids:
            if recent_failed:
                pairs[event_id] = {"projection_unavailable": _rl.READ_FAILED}
                errored_ids.add(event_id)
                continue
            try:
                pair = scheduled_card_pair(snaps, recent_by_event.get(event_id) or [], now=_now)
            except Exception:  # noqa: BLE001 — gotcha #42: one event, not the page
                logger.exception("scheduled card pair failed for event %s", event_id)
                errored_ids.add(event_id)
                continue
            if pair is not None:
                pairs[event_id] = pair
            continue
        try:
            pair = card_projected_pair(
                snaps,
                stored_status=card.get("stored_status"),
                served_status=card.get("served_status"),
                commence_time=card.get("commence_time"),
                sport_key=card.get("sport_key"),
                live_boundary_at=card.get("live_boundary_at"),
                period=card.get("period"),
                # #12938: live cards project from current lines only.
                state_changed_at=card.get("state_changed_at"),
                books_sit_out=bool(card.get("books_sit_out")),
            )
        except Exception:  # noqa: BLE001 — gotcha #42: one event, not the page
            logger.exception("card projected pair failed for event %s", event_id)
            errored_ids.add(event_id)
            continue
        if pair is not None:
            pairs[event_id] = pair
    return pairs, errored_ids


async def read_card_projected_pairs(
    db: Any,
    cards: Iterable[dict],
    *,
    _use_cache: bool = True,
    preloaded_snapshots_by_event: dict[int, list] | None = None,
) -> dict[int, dict]:
    """``{event_id: pair}`` for the cards that may carry one, in ONE statement.

    Each card is `card_projection_card`'s dict (``live_boundary_at`` and
    ``period`` may be absent: no in-play object then). Cards that `card_projection_wanted` refuses are not read.
    Nothing is caught here: the caller decides what a failed read costs.
    """
    wanted: dict[int, dict] = {}
    for card in cards:
        if not card.get("books_sit_out") and card_projection_wanted(
            card.get("served_status"), card.get("sport_key")
        ):
            wanted[int(card["id"])] = card
    if not wanted:
        return {}

    uncached_kwargs = (
        {"preloaded_snapshots_by_event": preloaded_snapshots_by_event}
        if preloaded_snapshots_by_event is not None
        else {}
    )
    use_cache = (
        _use_cache
        and isinstance(db, AsyncSession)
        and card_projection_cache_enabled()
    )
    if use_cache:
        cached_pairs, uncached_cards, miss_keys = await _resolve_cached_scheduled_cards(wanted)
        if not uncached_cards:
            return cached_pairs
        uncached_wanted = {int(c["id"]): c for c in uncached_cards}
        fresh_pairs, errored_ids = await _read_card_projected_pairs_uncached(
            db, uncached_wanted, **uncached_kwargs
        )
        await _store_cached_scheduled_cards(miss_keys, fresh_pairs, skip_ids=errored_ids)
        cached_pairs.update(fresh_pairs)
        return cached_pairs

    pairs, _ = await _read_card_projected_pairs_uncached(db, wanted, **uncached_kwargs)
    return pairs


_DEFAULT_READ_CARD_PROJECTED_PAIRS = read_card_projected_pairs


_ROLLBACK_CLEANUP_BUDGET_S = 1.0


async def _rollback_session_after_abort(db: Any) -> None:
    """Clear an invalidated session transaction after a savepoint abort (#14819)."""
    rollback = getattr(db, "rollback", None)
    if not callable(rollback):
        return
    try:
        async with asyncio.timeout(_ROLLBACK_CLEANUP_BUDGET_S):
            res = rollback()
            if inspect.isawaitable(res):
                await res
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — never mask optional read degradation
        logger.warning(
            "card_projected_pair: outer session rollback after abort failed (#14819)",
            exc_info=True,
        )


async def read_card_projected_pairs_bounded(
    db: Any,
    cards: list[dict],
    *,
    timeout_ms: int,
    preloaded_snapshots_by_event: dict[int, list] | None = None,
) -> dict[int, dict]:
    """`read_card_projected_pairs` under its own server-side bound.

    SAVEPOINT → ``SET LOCAL statement_timeout`` → the read → ROLLBACK TO
    SAVEPOINT. The read writes nothing, and rolling the savepoint back (never
    releasing it) reverts the SET LOCAL, so the bound cannot leak into a later
    stage on the same session. A statement that runs out raises
    ``QueryCanceledError`` out of the savepoint; the caller's catch turns it into
    "no pair". Bounding the wait from asyncio instead would cancel the statement
    mid-flight on the request session and bound the wait, not the session.

    No wanted card, or ``timeout_ms`` below the floor, means no round trip at all.
    """
    from app.utils import recent_line_readings as _rl

    if timeout_ms < CARD_PROJECTION_MIN_READ_MS:
        return {}
    wanted: dict[int, dict] = {}
    for card in cards:
        if not card.get("books_sit_out") and card_projection_wanted(
            card.get("served_status"), card.get("sport_key")
        ):
            wanted[int(card["id"])] = card
    if not wanted:
        return {}

    if read_card_projected_pairs is not _DEFAULT_READ_CARD_PROJECTED_PAIRS:
        async with db.begin_nested() as savepoint:
            await db.execute(text(f"SET LOCAL statement_timeout = '{int(timeout_ms)}ms'"))
            if preloaded_snapshots_by_event is not None:
                pairs = await read_card_projected_pairs(
                    db, cards, preloaded_snapshots_by_event=preloaded_snapshots_by_event
                )
            else:
                pairs = await read_card_projected_pairs(db, cards)
            await savepoint.rollback()
        return pairs

    use_cache = isinstance(db, AsyncSession) and card_projection_cache_enabled()
    cached_pairs: dict[int, dict] = {}
    miss_keys: dict[int, tuple[int, str, str, str]] = {}
    if use_cache:
        cached_pairs, uncached_cards, miss_keys = await _resolve_cached_scheduled_cards(wanted)
        if not uncached_cards:
            return cached_pairs
    else:
        uncached_cards = list(wanted.values())

    # Live cards first so if a cold multi-batch read exhausts its budget, live cards keep
    # their pairs while scheduled cards progressively fill L1 + L2 chunk by chunk.
    ordered_uncached = [
        c
        for c in uncached_cards
        if c.get("served_status") == "live" or c.get("stored_status") == "live"
    ] + [
        c
        for c in uncached_cards
        if not (c.get("served_status") == "live" or c.get("stored_status") == "live")
    ]
    batch_size = max(1, int(CARD_PROJECTION_BATCH_SIZE))
    batches = [
        ordered_uncached[idx : idx + batch_size]
        for idx in range(0, len(ordered_uncached), batch_size)
    ]

    deadline = time.monotonic() + (int(timeout_ms) / 1000.0)
    fresh_pairs: dict[int, dict] = {}
    completed_cards = 0
    uncached_kwargs = (
        {"preloaded_snapshots_by_event": preloaded_snapshots_by_event}
        if preloaded_snapshots_by_event is not None
        else {}
    )
    preloaded_lines_since = (
        _rl._utcnow() - _rl.PROJECTION_LINES_BOUND
        if preloaded_snapshots_by_event is not None
        else None
    )
    for batch_idx, batch in enumerate(batches):
        if batch_idx == 0:
            batch_timeout_ms = int(timeout_ms)
        else:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms < CARD_PROJECTION_MIN_READ_MS:
                logger.warning(
                    "card_projected_pair budget exhausted after %d/%d cards (%d/%d batches)",
                    completed_cards,
                    len(ordered_uncached),
                    batch_idx,
                    len(batches),
                )
                break
            batch_timeout_ms = min(int(timeout_ms), remaining_ms)

        batch_wanted = {int(c["id"]): c for c in batch}
        batch_needs_db = preloaded_snapshots_by_event is None or any(
            eid not in preloaded_snapshots_by_event
            or (
                bool(preloaded_snapshots_by_event[eid])
                and _rl.card_in_scope(card.get("stored_status"), card.get("sport_key"))
                and bool(
                    _rl.books_needing_lines(
                        {eid: preloaded_snapshots_by_event[eid]},
                        since=preloaded_lines_since,
                    )
                )
            )
            for eid, card in batch_wanted.items()
        )
        entered_savepoint = False
        try:
            if batch_needs_db:
                async with db.begin_nested() as savepoint:
                    entered_savepoint = True
                    await db.execute(
                        text(f"SET LOCAL statement_timeout = '{batch_timeout_ms}ms'")
                    )
                    batch_pairs, batch_errored = await _read_card_projected_pairs_uncached(
                        db, batch_wanted, **uncached_kwargs
                    )
                    await savepoint.rollback()
            else:
                batch_pairs, batch_errored = await _read_card_projected_pairs_uncached(
                    db, batch_wanted, **uncached_kwargs
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "card_projected_pair batch %d/%d (size=%d, completed_cards=%d) aborted: %s",
                batch_idx + 1,
                len(batches),
                len(batch),
                completed_cards,
                exc,
            )
            if (
                not batch_needs_db
                or not entered_savepoint
                or getattr(db, "is_active", True) is False
            ):
                await _rollback_session_after_abort(db)
            break

        fresh_pairs.update(batch_pairs)
        completed_cards += len(batch)
        if use_cache and miss_keys:
            batch_miss_keys = {
                eid: miss_keys[eid] for eid in batch_wanted if eid in miss_keys
            }
            if batch_miss_keys:
                await _store_cached_scheduled_cards(
                    batch_miss_keys, batch_pairs, skip_ids=batch_errored
                )

    if cached_pairs:
        cached_pairs.update(fresh_pairs)
        return cached_pairs
    return fresh_pairs
