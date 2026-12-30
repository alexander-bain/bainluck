"""Prop-family API: grouped prop families for a team.

``GET /api/teams/{identifier}/prop-families`` loads a team's futures/prop
markets and returns them grouped into prop families (Next Team, award
races, threshold ladders) via ``app.utils.prop_families``.

The team → props matching mirrors the pattern in ``app.routes.user``
``_query_team_futures`` (team_id FK + full team-name ILIKE + roster player
name ILIKE), reproduced here rather than shared to avoid coupling — this
route is public read-only and does not need the round-robin/coherence
post-processing that ``_query_team_futures`` applies for the "Your Teams'
Odds" surface.

LAT-P138 (2026-08-30) — WHAT A TEAM PAGE COST BEFORE THIS FILE HAD A CACHE.
First touch per team, production ``64b7a034``, ``x-timing-split`` server time,
seven teams, every one of them a page reachable in one tap from search:

    kansas-city-chiefs  16,797 ms   los-angeles-dodgers  9,448 ms
    boston-red-sox      10,962 ms   dallas-cowboys       8,756 ms
    new-york-yankees     7,518 ms   los-angeles-lakers   2,910 ms
    boston-celtics       2,627 ms

Three consecutive Chiefs reads went 16,797 -> 11,342 -> 3,992 ms: there was no
response cache of any kind, so what looked like warming was Postgres buffer
warming and every visitor paid a fresh build. `EXPLAIN (ANALYZE)` on the Chiefs'
own patterns says where it goes — **41 separate GIN trigram probes, of which 35
match nothing**:

    fk branch            1.5 ms   (index scan, 32 rows)
    outcome-name branch 13,107 ms (BitmapOr of 41 bitmap index scans, 96 rows)
    market-name branch   2,990 ms (BitmapOr of 41 bitmap index scans, 76 rows)

Cost is LINEAR IN PROBE COUNT (41 patterns 13.4 s vs the same 10 patterns
2.2 s), and probe count is the roster: 65 Chiefs, capped at
``_MAX_ROSTER_PATTERNS``. Only 367 of 9,625 teams carry a roster at all, so this
is a ~367-team population, not a long tail — and those are exactly the teams a
person searches for.

Two changes, both here:

1. ``ILIKE ANY (ARRAY[...])`` instead of an N-way ``OR`` of ``ILIKE``. Same
   predicate by definition (``x ILIKE ANY (ARRAY[a,b])`` IS ``x ILIKE a OR x
   ILIKE b``), and measured to return the same rows — 96 and 76 for the Chiefs
   on both spellings — but Postgres plans it as ONE index scan with a
   ScalarArrayOp rather than a 41-way ``BitmapOr``. Four paired trials,
   interleaved so buffer warming could not pick the winner: outcome branch
   8,200 -> 4,821 and 7,018 -> 4,759 ms; market branch 6,733 -> 6,217 and
   4,830 -> 1,837 ms.
2. The response cache tier this route never had, adopted (not invented) from
   ``utils/event_concept_cache`` exactly as ``routes/hub.py`` adopted it.

⚠️ The pre-measurement above rendered the patterns as SQL literals (``db-query``
takes no parameters). The route BINDS them, as it already did for the ``OR``
form — so both spellings depend on the same custom-plan behaviour that
production demonstrably has today (a generic plan could not use the trigram
index for either form, and the ``OR`` form is measurably using it). The
post-deploy first-touch read on this endpoint is the falsifier.
"""

import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import Text, and_, any_, literal, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Team, FuturesMarket, FuturesOutcome, Sport
from app.routes.futures import (
    _board_has_a_verdict,
    _fleet_newest_observation,
    withheld_price_outcome_ids_for_markets,
)
from app.services import get_db
from app.utils.event_concept_cache import (
    AVAILABILITY_LIVE,
    AVAILABILITY_STALE_OK,
    ENVELOPE_FIELD,
    LOSS_PARTIAL,
    QUALITY_FULL,
    ConceptCacheKeys,
    acquire_refresh_lock,
    cache_keys,
    encode_payload,
    get_client,
    note_build_loss,
    publish_mirror_if_unchanged,
    read_slot,
    read_slot_raw,
    release_refresh_lock,
    setex_if_unchanged,
    stamp_envelope,
    take_build_quality,
    with_availability,
    write_payload,
)
from app.utils.market_team_sport import (
    link_crosses_conference,
    link_crosses_gender,
    link_crosses_league,
    market_event_slug,
    sport_key_llm_category,
)
from app.utils.prop_families import group_prop_families, resolve_family_key
from app.utils.sport_keys import league_family_identity
from app.utils.statement_timeout import is_statement_timeout

logger = logging.getLogger(__name__)

router = APIRouter()

# Terminal statuses we still want to surface so a settled prop can be
# labelled WHAT-HIT (bug b) rather than dropped.
_INCLUDED_STATUSES = ["open", "resolved", "closed", "settled", "suspended"]

_MAX_ROSTER_PATTERNS = 40

#: #2311: the most roster patterns ONE statement carries. A roster branch's
#: patterns are split into statements of at most this many, run in turn under
#: the branch's ONE `_BRANCH_TIMEOUT_MS` (never 12 s each — the warm task's
#: 60 s per-team wait would cancel the whole build first), then merged by
#: outcome id, re-ordered and re-capped exactly as the single statement was.
#: Why: cost is not linear at the top of the curve. Measured on production
#: (#2311 issuecomment-6380162532): 10 patterns 2.2 s, 41 patterns 13.4 s — the
#: single statement trips the 12 s ceiling on every large NFL roster, so the
#: unbudgeted rebuild lands `branch_timeout:outcome_roster`/`market_roster` and
#: never a full build. That measurement is the hypothesis, not a guarantee:
#: chunks that do not finish inside the branch's deadline still report
#: `branch_timeout:` and the build stays `partial`.
_ROSTER_CHUNK_PATTERNS = 10

#: How long ONE branch may run. Unchanged in value and in meaning from the
#: `SET LOCAL statement_timeout = '12000'` this route has carried since #1197 —
#: LAT-P145 changed who survives the expiry, deliberately not how long the
#: expiry takes, so no team that completes today starts failing tomorrow.
_BRANCH_TIMEOUT_MS = 12000

#: What a READER may spend on a whole cold build, across all branches. `None`
#: means "no reader is waiting" and restores the per-branch budget exactly.
#:
#: LAT-P164 (#2383) — WHY A TOTAL BUDGET AND NOT A SMALLER PER-BRANCH ONE.
#: `_BRANCH_TIMEOUT_MS` bounds ONE statement, so four branches bound at 12 s
#: each is a 48-second reader. What the ring actually recorded is the middle of
#: that range: nine slow events on this endpoint in 24 h, **six of them clustered
#: at 12,376-12,969 ms**, every one `cache=none`. That cluster is not a cost, it
#: is the timeout — a reader waiting out an expiry and then being handed the page
#: without the content they waited for.
#:
#: 2,500 ms is sized from the branches that stay on the reader's path, measured
#: on production 2026-08-31 (`EXPLAIN ANALYZE`, Virginia Cavaliers' own patterns):
#: the FK branch is 7 ms and a SINGLE-pattern trigram probe is 222 ms warm, so
#: the budget is roughly 5x what the retained work costs and still 5x better than
#: the 12.4 s median it replaces.
_READER_BUDGET_MS = 2500

#: A branch is SKIPPED rather than started when less than this remains. Starting
#: a statement you have already computed cannot finish costs the reader the whole
#: remaining wait and returns nothing — the budget guard would become the new
#: failure mode it exists to prevent (`backfill_winners::_run_bounded`, gotcha
#: #42 in another costume — the same sentence LAT-P145 quoted one level up).
_MIN_BRANCH_MS = 250

#: The two loss vocabularies this module writes into `quality_reasons`, as
#: PREFIXES, because the difference between them is now load-bearing twice over
#: (CERT-557). `branch_timeout:` means the database was asked and ran out of
#: time; `branch_deferred:` means a budgeted reader chose not to ask. Only the
#: second is an IOU somebody still owes — see `_deferral_reasons`.
_REASON_TIMEOUT = "branch_timeout:"
_REASON_DEFERRED = "branch_deferred:"

#: The criteria, named. LAT-P145 made the names load-bearing: a branch that
#: times out is now REPORTED, by name, in the envelope's `quality_reasons`, so a
#: reader of the payload can tell "this team has no player props" from "we could
#: not read the player props in time".
#:
#: LAT-P164 SPLIT THE TWO NAME BRANCHES BY PATTERN CLASS, and the split is the
#: ship. The team-name pattern and the roster patterns were one query per column,
#: so they shared one fate and one cost — and they have neither in common:
#:
#:     Virginia Cavaliers, production, EXPLAIN ANALYZE 2026-08-31
#:       outcome branch, 41 patterns   11,830 ms   <- trips the 12 s expiry
#:       outcome branch,  1 pattern       222 ms   <- returns all 6 real rows
#:
#: Cost is linear in probe count (this module's header measured it, and LAT-P164
#: re-measured the curve: 1/2/5/10/20/41 patterns -> 222/107/646/768/1,990/4,752
#: ms warm), so 40 of the 41 probes are 97% of the bill. Splitting them buys two
#: separate things: the roster probe can be left off the reader's path, and — the
#: independent correctness win — a roster expiry no longer discards the
#: team-name rows that were already fetched beside it. That is LAT-P145's own
#: finding applied one level down: it stopped a branch erasing its SIBLINGS, and
#: this stops the expensive HALF of a branch erasing the cheap half.
_BRANCH_TEAM_ID = "team_id"
_BRANCH_OUTCOME_NAME = "outcome_name"
_BRANCH_MARKET_NAME = "market_name"
_BRANCH_OUTCOME_ROSTER = "outcome_roster"
_BRANCH_MARKET_ROSTER = "market_roster"

#: #8478: not a fetch branch but the step after them — the price screen the
#: market page runs. It reports through the same two reason prefixes so the
#: completion path treats it exactly like a branch: `branch_deferred:` is an IOU
#: the unbudgeted rebuild pays, `branch_timeout:` is a real expiry.
#:
#: #11534: and unlike a branch it FAILS CLOSED. A missing branch is content the
#: page lacks; a missing screen is a price the page should not print. So a screen
#: that is deferred, times out or fails withholds every market it would have
#: judged — the IOU is then owed for content, never paid in wrong numbers.
_BRANCH_PRICE_SCREEN = "price_screen"

#: #11534: the slice of `_READER_BUDGET_MS` the fetch branches leave for the
#: screen. Without it the roster probe — started, then cancelled by whatever is
#: LEFT — spent the whole budget on every rostered team, so every cold NFL build
#: deferred the screen (Steelers, Patriots, Chiefs, 2026-10-23, all
#: `branch_deferred:price_screen`). The screen is a reload of the family markets
#: by id plus at most four indexed reads (`withheld_price_outcome_ids_for_markets`);
#: the roster probe it is taken from never finishes inside the budget anyway.
_PRICE_SCREEN_RESERVE_MS = 750

#: #9610: the side screen, also a step after the fetch branches. It reports a
#: failure through `branch_timeout:` like the price screen, and it never defers.
_BRANCH_SIDE_SCREEN = "side_screen"

#: #9761 residue: a market whose own QUESTION names the NFL season. Polymarket's
#: player rushing-yards boards carry a slug that names no league
#: (``jeremiyah-love-rushing-yards-2026-27``) and no ``sport_id``, so
#: ``link_crosses_league`` has nothing to read; the question does: "Will
#: Jeremiyah Love have 899.5+ rushing yards in the 2026-27 NFL regular season?"
#: (61355765, and Jadarian Price's 61352844), matched on Notre Dame by roster
#: name. Read only as a refusal on a football team outside the NFL, never to
#: attach anything (notice 40: a title alone is not membership).
_NFL_SEASON_IN_NAME = re.compile(r"\bNFL\s+(?:regular\s+)?season\b", re.IGNORECASE)
_NFL_LEAGUE_FAMILY = league_family_identity("americanfootball_nfl")


def _name_crosses_into_nfl(name: str | None, team_sport_key: str | None) -> bool:
    """True when a market's name names the NFL season and the team is football outside it."""
    if not team_sport_key or not _NFL_SEASON_IN_NAME.search(name or ""):
        return False
    if sport_key_llm_category(team_sport_key) != "football":
        return False
    return league_family_identity(team_sport_key) != _NFL_LEAGUE_FAMILY


def _escape_like(s: str) -> str:
    """Escape special LIKE/ILIKE characters for safe pattern matching."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


#: #2311 — WHICH 40 names the cap keeps. Rosters arrive alphabetical, and only
#: football rosters exceed the cap (32 NFL teams up to 80 names, 14 NCAAF up to
#: 101, measured 2026-09-24), so the Chiefs searched "Alohi Gilman" through
#: "Matt Araiza" and never searched Mahomes, Kelce, Rice or Worthy — while Kelce
#: alone had 13 open markets naming him. The cap and its cost are unchanged; the
#: slots go to the positions markets are written about first. Lower tier = kept
#: first; ties keep roster order; unlisted positions sit between defense and the
#: never-propped line (OL/LS/P).
_FOOTBALL_POSITION_TIER: dict[str, int] = {
    **{p: 0 for p in ("QB", "RB", "HB", "WR", "TE", "FB")},
    **{p: 1 for p in ("PK", "K")},
    **{p: 2 for p in ("DE", "EDGE", "DT", "DL", "NT", "LB", "OLB", "ILB", "MLB")},
    **{p: 3 for p in ("CB", "S", "FS", "SS", "DB")},
    **{p: 5 for p in ("OL", "OT", "OG", "G", "C", "T", "LS", "P")},
}
_FOOTBALL_UNLISTED_TIER = 4
#: Codes no other sport's roster uses. "C", "G", "P", "S" all mean something
#: else in MLB/NBA/NHL, so the tiers above apply only to a roster that carries
#: one of these — a 41-name MLB roster must never push its catchers to the back.
_FOOTBALL_ONLY_POSITIONS = frozenset(
    {"QB", "WR", "TE", "RB", "LB", "CB", "OT", "OL", "DE", "DT", "LS", "EDGE"}
)


def _roster_name_coverage(team: Team) -> tuple[list[str], int]:
    """Roster names searched for player-prop matching, plus the total eligible.

    Returns ``(searched, total)``: at most ``_MAX_ROSTER_PATTERNS`` names, and
    how many eligible names the roster holds. A football roster over the cap
    is filled by ``_FOOTBALL_POSITION_TIER`` rather than alphabetically (#2311);
    every other roster keeps its stored order, as before.
    """
    entries: list[tuple[str, str | None]] = []
    roster = getattr(team, "roster_players", None)
    if roster and isinstance(roster, list):
        for item in roster:
            pos = None
            if isinstance(item, dict):
                nm = item.get("name")
                pos = item.get("position")
            elif isinstance(item, str):
                nm = item
            else:
                nm = None
            if isinstance(nm, str) and len(nm.strip()) >= 4:
                entries.append(
                    (nm.strip(), pos.strip().upper() if isinstance(pos, str) else None)
                )
    total = len(entries)
    if total > _MAX_ROSTER_PATTERNS and any(
        pos in _FOOTBALL_ONLY_POSITIONS for _, pos in entries
    ):
        # `sorted` is stable, so ties keep roster order.
        entries = sorted(
            entries,
            key=lambda e: _FOOTBALL_POSITION_TIER.get(e[1] or "", _FOOTBALL_UNLISTED_TIER),
        )
    return [nm for nm, _ in entries[:_MAX_ROSTER_PATTERNS]], total


def _roster_player_names(team: Team) -> list[str]:
    """Extract roster player names for player-prop family matching."""
    return _roster_name_coverage(team)[0]


# ---------------------------------------------------------------------------
# Cache tier (LAT-P138) — policy lives in `utils/event_concept_cache.py`
# ---------------------------------------------------------------------------
#
# The THIRD customer of that module, adopted the way `routes/hub.py` adopted it
# (ruling 005, extract-on-touch; contract in `docs/contracts/cache-envelope.md`).
# Nothing about the policy is re-implemented here: same envelope, same 24h
# mirror, same single-flight refresh lock, same "an empty build never overwrites
# a good mirror" ordering.

#: 🔴 VERSIONED, AND BUMPED WHEN WHAT A BUILD MAY SERVE NARROWS (#11534). The
#: 24h mirror outlives the 15-minute primary, and a partial build never replaces
#: a mirror that reads `full` (CERT-480). So a mirror written BEFORE a withholding
#: rule shipped is served again on every primary miss for up to a day — on
#: 2026-10-23 the Patriots' 17:22Z mirror still carried `KXNFLSBMVP-26` (last
#: season's Super Bowl MVP, 18 legs) after the fix went live, because every
#: rebuild since loses its roster branches and lands `partial`. A new prefix
#: makes every pre-fix entry a miss; the old keys expire on their own TTL.
#: v3 (#11568): finished past-season boards no longer form a race.
#: v4 (#11545): another side's win leaves the page and live races lead.
PROP_FAMILIES_CACHE_PREFIX = "bainluck:prop_families:v4:"

#: How fresh a *live* hit is. Prop families are season-long questions ("Next
#: Team", MVP races, threshold ladders) whose probabilities move on the futures
#: poll cadence, not on a game clock — 15 minutes is the freshness this surface
#: needs. Expiry no longer costs the reader a rebuild, so this is not a latency
#: knob: past it a reader gets the mirror in milliseconds and one background
#: rebuild is scheduled behind them.
PROP_FAMILIES_PRIMARY_TTL = 900

#: How often ONE key may spend a background build trying to settle its deferrals.
#:
#: 🔴 THE SINGLE-FLIGHT LOCK IS NOT A RATE BOUND, AND CERT-557 IS WHY THIS EXISTS.
#: `REFRESH_LOCK_TTL` is 120 s and it answers "how many builders at once", not
#: "how often". A live primary that carries a deferral is served for a whole
#: `PROP_FAMILIES_PRIMARY_TTL`, so a completion dispatch gated only by the lock
#: would fire up to `900 // 120` = 7 times per team per window — seven
#: unbudgeted builds, 2.6-16.8 s each, on a database `pg:diagnose` rates RED on
#: hit rate. One attempt per window is the retry the deferral needs and the most
#: the database should be asked for: the reader is already being served in
#: milliseconds from the primary either way, so a second attempt inside the same
#: window buys the page nothing it is not already getting.
COMPLETION_ATTEMPT_TTL = PROP_FAMILIES_PRIMARY_TTL


def _completion_attempt_key(keys: ConceptCacheKeys) -> str:
    """The marker naming "this key has already spent a completion attempt".

    Derived from the primary key rather than added to `ConceptCacheKeys`: the
    four-key layout is shared with the competition hub (#1651) and this is one
    tier's own bookkeeping, not a policy every adopter of the layout inherits.
    """
    return f"{keys.primary}:completing"


def _claim_completion_attempt(rc, keys: ConceptCacheKeys) -> bool:
    """Take this window's one completion attempt, or report that it is spent.

    `SET NX EX` — the same primitive as the refresh lock, a different question.
    Fails CLOSED (returns False) when Redis cannot be reached: an unreachable
    Redis is not a licence to dispatch an unbounded number of unbudgeted builds,
    and the reader is being served from the primary regardless. The marker is
    never released; it is a rate bound, not a lock, and releasing it would
    restore exactly the seven-attempts-per-window shape it exists to prevent.
    """
    if rc is None:  # no client, so no bound can be taken — decline (see above)
        return False
    try:
        return bool(
            rc.set(
                _completion_attempt_key(keys), "1", nx=True, ex=COMPLETION_ATTEMPT_TTL
            )
        )
    except Exception:
        return False


def prop_families_cache_keys(team_id: int, cap: int) -> ConceptCacheKeys:
    """The four Redis keys one team's prop-family answer owns.

    🔴 KEYED ON THE RESOLVED TEAM ID, NEVER ON THE URL IDENTIFIER. The route
    accepts a slug OR an integer id for the same team, and #1204 registers
    retired legacy slugs that resolve to the same row — three spellings, one
    answer. Keying on the raw identifier would give one team up to three cache
    entries, and a producer that warmed the slug would leave the id spelling
    cold forever.

    `cap` is in the key because it SHAPES THE ANSWER (it is the per-branch
    LIMIT). This is the `search_cache` rule — one key builder, and its
    parameters are exactly the answer-shaping parameters — applied here so a
    `?limit=` reader can never be served a differently-bounded payload.
    """
    return cache_keys(f"{int(team_id)}:{int(cap)}", prefix=PROP_FAMILIES_CACHE_PREFIX)


def _resolve_cap(limit: int) -> int:
    """The per-branch LIMIT, bounded. One implementation, because it is half of
    the cache key and the route and the warmer must agree on it exactly."""
    return max(1, min(limit, 2000))


def envelope_quality(payload: Any) -> tuple[str | None, list[str]]:
    """The stamped quality and its reasons, from a payload that may be anything.

    ONE reader of the envelope, exported, because CERT-557 found the route and
    the background task disagreeing about what a build had achieved: the route
    inspected `quality` and the task inspected only the `degraded` boolean, so a
    build that kept the cheap rows and lost the roster was `partial` to one and
    a completed rebuild to the other. Two callers reading one field two ways is
    how a false green is built; there is now one function and both call it.

    Returns `(None, [])` for anything without a readable envelope — the shape a
    total loss returns, deliberately unstamped, and the shape a caller must not
    mistake for `full`.
    """
    if not isinstance(payload, dict):
        return None, []
    envelope = payload.get(ENVELOPE_FIELD)
    if not isinstance(envelope, dict):
        return None, []
    quality = envelope.get("quality")
    reasons = envelope.get("quality_reasons")
    return (
        quality if isinstance(quality, str) else None,
        [r for r in reasons if isinstance(r, str)] if isinstance(reasons, list) else [],
    )


def _deferral_reasons(reasons: list[str]) -> list[str]:
    """The subset of `reasons` that are IOUs — branches nobody asked for yet.

    🔴 THE DISTINCTION IS THE BOUND, AND THAT IS WHY IT IS A FUNCTION (CERT-557).
    A partial we OWE and a partial the database CANNOT SERVE want opposite
    treatment from the completion path:

    * `branch_deferred:` — a budgeted reader skipped this branch to hand the page
      over in 2.5 s. Nothing has established the content is unreachable; we
      simply did not ask. Somebody must ask, unbudgeted, or the courtesy becomes
      a silent narrowing of the page.
    * `branch_timeout:` — the branch was started with the full 12 s ceiling and
      expired. Re-dispatching that immediately buys nothing and costs another
      twelve seconds on a database `pg:diagnose` already rates RED; it is the hot
      loop, not the fix. It is reported (see the refresh task's terminal) and
      left for the residual structural work named on #2383.

    Collapsing the two would either strand the deferral or hammer the timeout.
    """
    return [r for r in reasons if r.startswith(_REASON_DEFERRED)]


def _schedule_refresh(rc, keys: ConceptCacheKeys, team_id: int, cap: int) -> None:
    """Kick exactly one background rebuild for this team and return immediately.

    Single-flight: a burst of readers behind one TTL expiry produces one rebuild,
    not one per reader — which matters more here than anywhere else in the repo,
    because one rebuild is seconds of database time.

    The owner token travels WITH the dispatch because this request acquires the
    lock and the worker releases it (#1678 finding 1). Best-effort throughout: the
    caller has already decided to serve the mirror, and nothing here may turn a
    served page into an error.
    """
    token = acquire_refresh_lock(rc, keys)
    if not token:
        return
    try:
        from app.tasks import celery_app

        celery_app.send_task(
            "app.tasks.refresh_prop_families",
            args=[int(team_id), int(cap), token],
            queue="background",
        )
    except Exception:
        logger.warning(
            "prop-families: refresh dispatch failed for team %s", team_id, exc_info=True
        )
        release_refresh_lock(rc, keys, token)


async def resolve_team(db: AsyncSession, identifier: str) -> Team | None:
    """Resolve a team by integer id or slug. Shared with the warmer so the two
    cannot disagree about which row an identifier names."""
    team_filter = Team.slug == identifier
    try:
        team_id = int(identifier)
        team_filter = or_(Team.id == team_id, Team.slug == identifier)
    except ValueError:
        pass
    result = await db.execute(select(Team).where(team_filter))
    return result.scalars().first()


async def build_prop_families(
    team: Team, db: AsyncSession, cap: int, budget_ms: int | None = None
) -> tuple[dict, bool]:
    """Build one team's prop-family payload. Returns ``(payload, unusable)``.

    ``budget_ms`` is the TOTAL wall-clock a caller may spend across all branches,
    or ``None`` for "nobody is waiting" — the background rebuild, where the
    per-branch bound is the only bound and the behaviour is unchanged. It
    defaults to ``None`` so that a caller must ASK to be bounded: a producer that
    silently inherited a reader's budget would quietly stop producing the
    complete answer the reader is being deferred to.

    `unusable` is True only when EVERY branch failed, i.e. when the empty
    `families` list is entirely an ARTEFACT rather than an answer. The caller must
    never cache that — a 24h mirror holding a timeout's empty page would freeze an
    empty section for a day (gotcha #53: an empty 200 is a response shape, not an
    absence).

    🔴 LAT-P145 — ONE BRANCH'S TIMEOUT NO LONGER ERASES THE OTHER TWO.
    The three criteria used to run inside ONE transaction under ONE
    ``SET LOCAL statement_timeout``, and the handler that caught the expiry
    returned an empty payload. Postgres aborts a transaction whose statement is
    cancelled, so the expiry of branch 2 did three things at once: it lost branch
    2's rows, it made branch 3 unrunnable, and it threw away branch 1's rows,
    which had already been fetched and were sitting in memory. Measured on
    production ``944c466e``, 2026-08-30, three NFL team pages:

        new-york-giants      12,638 ms   q=3  unfinished=1  families 0  no envelope
        green-bay-packers    12,658 ms   q=3  unfinished=1  families 0  no envelope
        pittsburgh-steelers  12,908 ms   q=3  unfinished=1  families 0  no envelope

    ``q=3`` is the tell: `after_cursor_execute` does not fire for a cancelled
    cursor, so the three COMPLETED statements are `resolve_team`, the `SET LOCAL`
    and **the team_id branch** — which had returned its rows (27, 29 and 31
    respectively, counted in the same minute) before the discard. And because a
    build that returns nothing is deliberately never cached, the next reader
    repeated the whole thing: 13 requests in one four-minute window at 12.06-12.19 s
    each, all on the same permanently-uncacheable page.

    This is `backfill_winners::_run_bounded`'s lesson in another costume, and that
    file says it in as many words: *"A budget guard that takes down the parts AFTER
    it is not a budget guard, it is a new failure mode (gotcha #42 in another
    costume)."* Here it took down the part BEFORE it as well.

    So each branch now runs bounded, materialised and contained:

    * its own ``SET LOCAL``, in its own transaction, at the SAME 12 s — the
      completeness of a build that succeeds today is untouched (#2311: a roster
      branch is several statements of at most ``_ROSTER_CHUNK_PATTERNS``
      patterns, and they SHARE that one 12 s; any chunk unread leaves the whole
      branch reported lost);
    * its rows copied to plain dicts BEFORE the next branch can roll back, because
      a rollback expires every ORM object in the session and `expire_on_commit`
      does not prevent it (gotcha #6);
    * an expiry recorded as ``LOSS_PARTIAL`` against the envelope contract and the
      loop CONTINUED, so branch 3 gets its turn.

    Only a real error is loud. `is_statement_timeout` keeps the containment narrow
    on purpose: a genuine query defect must not be filed as "ran out of time".
    """
    # Match a team's props by three criteria: team_id FK, full team-name ILIKE
    # (on outcome AND market names), and roster player-name ILIKE. These MUST be
    # run as SEPARATE, per-index queries rather than a single or_() over the join.
    #
    # #1249 / #1197 (r262): a single `or_(team_id == X, name ILIKE '%…%', …)`
    # mixing the FK branch with many leading-wildcard ILIKE patterns (team name +
    # up to 40 roster players, on BOTH outcome and market names) defeats every
    # index and seq-scans the ~1.2M-row futures_outcomes ⋈ futures_markets join.
    # Measured live at ~12.5s for the Yankees — tripping the statement_timeout
    # below into an empty degrade, which zeroed team yield and blocked the cohort
    # card (L2-167). Mirror _query_team_futures's proven fix (routes/user.py
    # r259): run each criterion as its OWN query so it hits its OWN index
    # (ix_futures_outcomes_team_id for the FK branch; the GIN trigram indexes
    # ix_futures_outcomes_name_trgm and ix_futures_markets_name_trgm for the two
    # name branches), then merge/dedup by outcome id. Same rows, each branch
    # index-served.
    #
    # LAT-P138: the two name branches say `ILIKE ANY (ARRAY[...])`, not an N-way
    # `or_()`. Identical predicate — `x ILIKE ANY (ARRAY[a,b])` IS
    # `x ILIKE a OR x ILIKE b` — and measured to return identical rows, but the
    # planner reads it as ONE index scan with a ScalarArrayOp instead of a 41-way
    # BitmapOr of 41 bitmap index scans, 35 of which matched nothing. The header
    # carries the four interleaved paired trials.
    _cap = _resolve_cap(cap)
    _base_filters = (
        FuturesMarket.event_id.is_(None),
        FuturesMarket.status.in_(_INCLUDED_STATUSES),
    )

    def _branch(cond):
        return (
            select(FuturesOutcome, FuturesMarket)
            .join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
            .where(and_(*_base_filters, cond))
            .order_by(FuturesOutcome.current_probability.desc().nulls_last())
            .limit(_cap)
        )

    # Name patterns drive the trigram branches; the FK branch needs no pattern.
    # LAT-P164: the team's own name and its roster are kept APART, because they
    # have different costs (1 probe vs up to 40) and different yields, and the
    # branch order below spends the reader's budget on the cheap one first.
    _team_pats: list[str] = []
    if team.name:
        _team_pats.append(f"%{_escape_like(team.name.strip())}%")
    _roster_names, _roster_total = _roster_name_coverage(team)
    _roster_pats: list[str] = [
        f"%{_escape_like(player)}%" for player in _roster_names
    ]

    def _ilike_any(col, pats: list[str]):
        # One ScalarArrayOp per column → a single GIN trigram index scan for that
        # column, NOT one bitmap index scan per pattern and NOT a join-wide seq
        # scan. `literal(..., ARRAY(Text))` binds the patterns as one text[]
        # parameter, exactly as the `or_()` form bound them one at a time.
        return col.ilike(any_(literal(pats, ARRAY(Text))))

    # #2311: a roster branch is its patterns in statements of at most
    # `_ROSTER_CHUNK_PATTERNS`. Every other branch is one statement, as before.
    _roster_chunks = [
        _roster_pats[i:i + _ROSTER_CHUNK_PATTERNS]
        for i in range(0, len(_roster_pats), _ROSTER_CHUNK_PATTERNS)
    ]

    # ORDERED CHEAPEST-AND-SUREST FIRST, because a budget spends itself in order
    # and whatever it cannot reach is what gets deferred. The FK branch is the
    # team's own futures (7 ms, indexed); the team-name probes are one pattern
    # each; the roster probes are the 40 that cost 97% of the build.
    branches: list[tuple[str, list]] = [
        (_BRANCH_TEAM_ID, [FuturesOutcome.team_id == team.id])  # FK branch (indexed)
    ]
    if _team_pats:
        branches.append((_BRANCH_OUTCOME_NAME, [_ilike_any(FuturesOutcome.name, _team_pats)]))
        branches.append((_BRANCH_MARKET_NAME, [_ilike_any(FuturesMarket.name, _team_pats)]))
    if _roster_chunks:
        branches.append(
            (_BRANCH_OUTCOME_ROSTER,
             [_ilike_any(FuturesOutcome.name, c) for c in _roster_chunks])
        )
        branches.append(
            (_BRANCH_MARKET_ROSTER,
             [_ilike_any(FuturesMarket.name, c) for c in _roster_chunks])
        )

    # 🔴 SCALARS BEFORE THE FIRST BRANCH RUNS. A branch that times out rolls its
    # transaction back, and a rollback EXPIRES every ORM object in the session —
    # `expire_on_commit=False` does not prevent it (gotcha #6). `team` is read
    # again when the payload is assembled, several branches later, and re-reading
    # an expired attribute inside a route is the lazy-load crash class. Copy now,
    # while the instance is still live.
    _team_id = int(team.id)
    _team_name = team.name
    _team_slug = getattr(team, "slug", None)
    _team_sport_id = getattr(team, "sport_id", None)
    _aliases = getattr(team, "alternate_names", None)
    _team_spellings = tuple(
        n
        for n in [_team_name, *(_aliases if isinstance(_aliases, list) else [])]
        if isinstance(n, str) and n.strip()
    )

    def _payload(families: list) -> dict:
        out = {
            "team": {"id": _team_id, "name": _team_name, "slug": _team_slug},
            "families": families,
            "total_families": len(families),
        }
        # #2311: the roster search declares itself, so "no props for this
        # player" and "this player was never searched" are distinguishable.
        # Machine-readable only (notice 34 keeps coverage counts off the page).
        # Omitted for rosterless teams so their payloads are unchanged.
        if _roster_total:
            out["roster_search"] = {
                "searched": len(_roster_names),
                "total": _roster_total,
                "truncated": len(_roster_names) < _roster_total,
            }
        return out

    # #1197 / #1239: statement_timeout stays as a backstop so any pathological
    # branch fails fast and the endpoint degrades rather than hanging the dyno to
    # a 503. LAT-P145: it is now set per branch, so the expiry ends ITS OWN branch
    # and nothing else.
    by_market: dict[int, dict] = {}
    # market id -> (name, sport_id, source, external_id): the side screen's
    # inputs (#9610), kept off the entry so they never reach the payload.
    side_inputs: dict[int, tuple] = {}
    _seen_oids: set[int] = set()
    lost: list[str] = []
    deferred: list[str] = []

    # LAT-P164: the reader's TOTAL budget, spent in branch order. `budget_ms is
    # None` is the background path — nobody is waiting, so the per-branch bound
    # is the only bound and behaviour is byte-for-byte what it was.
    _t0 = time.monotonic()
    # #11534: the branches stop short of the budget by the screen's reserve.
    _fetch_budget_ms = (
        None if budget_ms is None else budget_ms - _PRICE_SCREEN_RESERVE_MS
    )

    for _name, _conds in branches:
        # #2311: ONE deadline per branch, however many statements it is. A
        # one-statement branch reads 12,000 here exactly as it always did.
        _branch_t0 = time.monotonic()
        _rows: list[dict] = []
        _branch_oids: set[int] = set()
        _branch_lost = False
        _branch_deferred = False
        for _chunk_i, _cond in enumerate(_conds):
            _timeout_ms = _BRANCH_TIMEOUT_MS - int((time.monotonic() - _branch_t0) * 1000)
            if _fetch_budget_ms is not None:
                _remaining = _fetch_budget_ms - int((time.monotonic() - _t0) * 1000)
                if _remaining < _MIN_BRANCH_MS:
                    # NOT started. A cancelled statement still costs its full wait,
                    # so a branch we already know cannot finish is skipped outright
                    # and reported — the reader gets the page now and the background
                    # rebuild scheduled behind them fills this in for everyone after.
                    _branch_deferred = True
                    break
                _timeout_ms = min(_remaining, _timeout_ms)
            if _timeout_ms < _MIN_BRANCH_MS:
                # #2311: the branch's own 12 s is spent with chunks still unread.
                # That is the single statement's expiry, reached in pieces — a
                # `branch_timeout:`, never a full branch.
                logger.warning(
                    "prop-families: %s branch timed out for team %s at chunk %d/%d — "
                    "serving the chunks and branches that landed",
                    _name, _team_id, _chunk_i + 1, len(_conds),
                )
                _branch_lost = True
                break
            try:
                await db.execute(text(f"SET LOCAL statement_timeout = '{_timeout_ms}'"))
                _result = (await db.execute(_branch(_cond))).all()
            except Exception as exc:  # noqa: BLE001 — classified below, then contained
                # The transaction is aborted by the cancellation; roll it back so the
                # NEXT branch gets a usable session instead of "current transaction is
                # aborted". This is `_run_bounded`'s recovery, read-only.
                try:
                    await db.rollback()
                except Exception:
                    logger.warning(
                        "prop-families: rollback after %s branch failed for team %s",
                        _name, _team_id, exc_info=True,
                    )
                if is_statement_timeout(exc):
                    logger.warning(
                        "prop-families: %s branch timed out for team %s after %d ms — "
                        "serving the branches that landed",
                        _name, _team_id, _timeout_ms,
                    )
                else:
                    # Narrow containment (gotcha #45): a real query defect is not a
                    # budget expiry and must not be filed as one.
                    logger.exception(
                        "prop-families: %s branch FAILED for team %s", _name, _team_id
                    )
                # #2311: the branch is lost, but its later chunks still get their
                # turn inside the branch's deadline, and its earlier chunks keep
                # their rows — the reason below says the branch is incomplete.
                _branch_lost = True
                continue

            # Copy to plain data NOW: the next chunk's or branch's rollback would
            # expire these instances (gotcha #6). A row two chunks both matched is
            # one row — it must not take two of the cap's places.
            for outcome, market in _result:
                if outcome.id in _branch_oids:
                    continue
                _branch_oids.add(outcome.id)
                _rows.append({
                    "oid": outcome.id,
                    "o_name": outcome.name,
                    "o_prob": outcome.current_probability,
                    "o_winner": outcome.is_winner,
                    "m_id": market.id,
                    "m_name": market.name,
                    "m_source": market.source,
                    "m_group_id": market.group_id,
                    "m_status": market.status,
                    "sport": getattr(market, "llm_sport_category", None),
                    "m_resolution_date": market.resolution_date,
                    "m_metadata": market.market_metadata,
                    "m_sport_id": getattr(market, "sport_id", None),
                    "m_external_id": getattr(market, "external_id", None),
                })

        if len(_conds) > 1:
            # #2311: the statement's own ORDER BY and LIMIT, re-applied to the
            # union of its chunks. Each chunk returned its own top `_cap`, which
            # holds every row of the union's top `_cap` that it matched, so this
            # is the single statement's selection (ties aside, which Postgres
            # never ordered either). `sorted` is stable; NULLs last.
            _rows = sorted(
                _rows,
                key=lambda r: (r["o_prob"] is None,
                               -float(r["o_prob"]) if r["o_prob"] is not None else 0.0),
            )[:_cap]
        if _branch_lost:
            lost.append(_name)
        elif _branch_deferred:
            deferred.append(_name)

        # Materialise inside the loop. The rows are already plain data (copied
        # per chunk above), so no later rollback can expire them.
        for row in _rows:
            oid = row["oid"]
            if oid in _seen_oids:
                continue
            _seen_oids.add(oid)
            entry = by_market.get(row["m_id"])
            if entry is None:
                entry = {
                    "market_id": row["m_id"],
                    "name": row["m_name"],
                    "source": row["m_source"],
                    "group_id": row["m_group_id"],
                    "status": row["m_status"],
                    # #6630: the sport scope. Six live markets key to
                    # `defensive player of the year` across basketball,
                    # football and the WNBA, so the family key alone cannot
                    # tell two sports' awards apart. Only splits a family when
                    # two different sports are actually present.
                    # Read with `getattr` in the copy above, not attribute
                    # access: this loop is driven by test doubles as well as
                    # ORM rows, and a missing scope degrades to today's
                    # behaviour (no split) rather than a 500.
                    # `test_the_scope_column_exists_on_the_model` is the guard
                    # that keeps the default from silently becoming the only
                    # path if the column is ever renamed.
                    "sport": row["sport"],
                    "resolution_date": (
                        row["m_resolution_date"].isoformat()
                        if row["m_resolution_date"] else None
                    ),
                    "market_metadata": row["m_metadata"],
                    "outcomes": [],
                }
                by_market[row["m_id"]] = entry
                side_inputs[row["m_id"]] = (
                    row["m_name"],
                    row["m_sport_id"],
                    row["m_source"],
                    row["m_external_id"],
                )
            prob = float(row["o_prob"]) if row["o_prob"] is not None else None
            entry["outcomes"].append(
                {
                    "outcome_id": oid,
                    "name": row["o_name"],
                    "probability": prob,
                    "is_winner": bool(row["o_winner"]),
                }
            )

    # Every branch gone is the old whole-request degrade, and it keeps the old
    # answer: an empty payload the caller must not store. A branch DEFERRED by
    # the budget counts here for the same reason a branch lost to an expiry
    # does: nothing ran, so an empty `families` is an artefact of the bound and
    # not an answer about this team (gotcha #53).
    if len(lost) + len(deferred) == len(branches):
        return _payload([]), True

    side_loss = await _withhold_other_side(
        db, by_market, side_inputs, _team_sport_id, _team_id, _team_name
    )
    screen_loss = await _withhold_refused_prices(db, by_market, budget_ms, _t0, _team_id)
    for entry in by_market.values():
        entry["page_team_names"] = _team_spellings
    payload = _payload(group_prop_families(list(by_market.values())))
    for _loss in (side_loss, screen_loss):
        if _loss:
            note_build_loss(payload, _loss, LOSS_PARTIAL)
    for _name in lost:
        # LOSS_PARTIAL, not LOSS_DEGRADED: the headline answer — this team's own
        # futures, via the FK branch — survived; what is missing is real content
        # beside it. The severity is declared HERE, at the swallow point, because
        # this is the only place that knows which branch was lost.
        note_build_loss(payload, f"{_REASON_TIMEOUT}{_name}", LOSS_PARTIAL)
    for _name in deferred:
        # A DIFFERENT REASON STRING, deliberately. `branch_timeout` means we
        # tried and the database ran out of time; `branch_deferred` means we
        # chose not to spend the reader's wait on it. Collapsing the two would
        # hide a real regression — a branch that starts timing out — inside a
        # reason that is expected and benign.
        note_build_loss(payload, f"{_REASON_DEFERRED}{_name}", LOSS_PARTIAL)
    return payload, False


async def _withhold_other_side(
    db: AsyncSession,
    by_market: dict[int, dict],
    side_inputs: dict[int, tuple],
    team_sport_id: int | None,
    team_id: int,
    team_name: str | None = None,
) -> str | None:
    """Drop every market that belongs to the other side of the team's sport (#9610).

    WHAT A READER SAW. Arsenal Women's page carried a "To Score" prop race of
    seven men's Arsenal fixtures ("Arsenal FC vs Coventry City: First Team",
    Kalshi ``KXEPLFTTS-26AUG21ARSCOV``). Arsenal Women's ``teams.name`` is
    "Arsenal", so the team-name branches match every "Arsenal" market, and
    nothing here asked which side a market is for. #9593 fixed the same leak in
    ``_query_team_futures``. This asks the same rule, ``link_crosses_gender``.

    #8072 (arm B): and every market whose Kalshi ticker names the other
    conference. The A's roster has its own Max Muncy, so the roster branch
    matched the Dodgers' Muncy's "NL MVP Winner?" (``KXMLBNLMVP-26``) and the
    Athletics' MVP card printed it. The resolver already refuses that link
    (``link_crosses_conference``); this asks the same rule.

    #9761: and every market whose venue id names another LEAGUE of the team's
    sport. Notre Dame's roster still lists Jeremiyah Love, Jadarian Price and
    Malachi Fields, so the roster branch matched Kalshi's NFL rookie board
    (``KXNFLOROTY-27``) and the page printed an "Offensive Rookie Of The Year"
    race after the linker had unbound every leg. ``link_crosses_league`` is the
    linker's own refusal (Kalshi series, Polymarket event slug). Where the venue
    id names no league, a market whose question names the NFL season is refused
    on a football team outside the NFL (``_name_crosses_into_nfl``).

    Returns a loss reason, or None. A team with no ``sport_id`` is not screened.
    A failed lookup FAILS OPEN (the page keeps today's rows) and says so in the
    envelope, like the price screen.
    """
    if team_sport_id is None or not by_market:
        return None
    sport_ids = {int(team_sport_id)} | {
        int(inputs[1]) for inputs in side_inputs.values() if inputs[1] is not None
    }
    try:
        rows = (
            await db.execute(
                select(Sport.id, Sport.key).where(Sport.id.in_(sorted(sport_ids)))
            )
        ).all()
        sport_keys = {int(sid): key for sid, key in rows}
    except Exception:  # noqa: BLE001 — contained; the page keeps today's rows
        try:
            await db.rollback()
        except Exception:
            logger.warning(
                "prop-families: rollback after side screen failed for team %s",
                team_id, exc_info=True,
            )
        logger.exception("prop-families: side screen FAILED for team %s", team_id)
        return f"{_REASON_TIMEOUT}{_BRANCH_SIDE_SCREEN}"

    team_sport_key = sport_keys.get(int(team_sport_id))
    for mid in list(by_market):
        name, sport_id, source, external_id = side_inputs[mid]
        market_sport_key = sport_keys.get(int(sport_id)) if sport_id is not None else None
        if (
            link_crosses_gender(name, team_sport_key, market_sport_key, source, external_id)
            or link_crosses_conference(source, external_id, team_sport_key, team_name)
            or link_crosses_league(
                source,
                external_id,
                team_sport_key,
                market_event_slug(by_market[mid].get("market_metadata")),
            )
            or _name_crosses_into_nfl(name, team_sport_key)
        ):
            del by_market[mid]
    return None


async def _withhold_refused_prices(
    db: AsyncSession,
    by_market: dict[int, dict],
    budget_ms: int | None,
    t0: float,
    team_id: int,
) -> str | None:
    """Drop every leg whose price the market's own page refuses (#8478).

    WHAT A READER SAW. The Eagles page's Next Team card read "Josh Allen —
    Philadelphia 47%", and the same row read 47% on the 49ers, Ravens and Chiefs
    pages: market 15475 stores ``yes_bid 0 / yes_ask 0.47`` on 26 destinations.
    Its Championship Game MVP card printed four players at 50% each from
    ``KXNFLSBMVP-26``, last season's game, every leg an empty book. The market
    page serves ``probability: null`` for all of them. This route never asked.

    ONE HELPER, NOT A SIXTH SPELLING. The refusal is
    ``withheld_price_outcome_ids_for_markets`` — the five arms the market page,
    league futures and the Discover card already share, batched to a constant
    query count. The arms read the WHOLE field (the broken-field arm sums every
    leg), so each market is reloaded with all its outcomes here rather than
    judged on the team-filtered legs the branches fetched.

    Only markets that can form a family are screened — a market with no family
    key never reaches the page, so screening it is load without a reader.

    WITHHOLDING, NEVER REWRITING (gotcha #21): a refused leg is removed, not
    re-priced. A market left with no legs is removed, so a one-entity row
    ("Malik Willis — Philadelphia") leaves the card instead of printing a dash,
    and a family left with fewer than two entities is not emitted at all.

    Returns a loss reason, or None. A screen that did not run FAILS CLOSED
    (#11534): deferred by the reader budget, expired or failed, it withholds
    every market it would have judged, and says so in the envelope, so the build
    is partial and never mistaken for full. It used to fail open, and on every
    cold build of a rostered team the budget was already spent, so the Steelers
    page printed ``KXNFLSBMVP-26`` — last season's game — at 50% a leg while
    ``/api/futures/479`` withheld all 79 legs. A blank Prop Races is the honest
    answer to "we could not check these prices"; the rebuild scheduled behind a
    partial fills it in. A board the helper could not read is omitted from its
    map and served as-is, its own documented failure direction.
    """
    ids = sorted(mid for mid, m in by_market.items() if resolve_family_key(m))
    if not ids:
        return None
    timeout_ms = _BRANCH_TIMEOUT_MS
    if budget_ms is not None:
        remaining = budget_ms - int((time.monotonic() - t0) * 1000)
        if remaining < _MIN_BRANCH_MS:
            _withhold_unscreened(by_market, ids)
            return f"{_REASON_DEFERRED}{_BRANCH_PRICE_SCREEN}"
        timeout_ms = min(remaining, _BRANCH_TIMEOUT_MS)
    try:
        await db.execute(text(f"SET LOCAL statement_timeout = '{timeout_ms}'"))
        markets = (
            await db.execute(
                select(FuturesMarket)
                .where(FuturesMarket.id.in_(ids))
                .options(selectinload(FuturesMarket.outcomes))
            )
        ).scalars().all()
        from app.utils.futures_price_screen import dated_trade_points

        withheld = await withheld_price_outcome_ids_for_markets(db, markets)
        for market in markets:
            stopped = await _board_staleness_withheld(db, market)
            if stopped:
                prices = withheld.setdefault(market.id, set())
                prices.update(stopped - dated_trade_points(prices).keys())
    except Exception as exc:  # noqa: BLE001 — classified below, then contained
        try:
            await db.rollback()
        except Exception:
            logger.warning(
                "prop-families: rollback after price screen failed for team %s",
                team_id, exc_info=True,
            )
        if is_statement_timeout(exc):
            logger.warning(
                "prop-families: price screen timed out for team %s after %d ms",
                team_id, timeout_ms,
            )
        else:
            logger.exception("prop-families: price screen FAILED for team %s", team_id)
        _withhold_unscreened(by_market, ids)
        return f"{_REASON_TIMEOUT}{_BRANCH_PRICE_SCREEN}"

    from app.utils.futures_price_screen import served_outcome_probability

    for mid, refused in withheld.items():
        entry = by_market.get(mid)
        if entry is None or (not refused and not dated_trade_points(refused)):
            continue
        entry["outcomes"] = [
            o for o in entry["outcomes"] if o.get("outcome_id") not in refused
        ]
        for outcome in entry["outcomes"]:
            probability = served_outcome_probability(
                outcome["outcome_id"], outcome["probability"], refused
            )
            outcome["probability"] = float(probability) if probability is not None else None
        if not entry["outcomes"]:
            del by_market[mid]
    return None


_UNSET_FLEET = object()


async def _board_staleness_withheld(
    db: AsyncSession,
    market,
    *,
    fleet_newest: Any = _UNSET_FLEET,
) -> set[int]:
    """The two board-level refusals the market page adds outside the six arms (#11534).

    ``withheld_price_outcome_ids_for_markets`` is the shared six arms, and
    ``get_futures_market`` unions two more terms outside them: per-leg staleness
    on an open board (#7537) and the stopped-board rule on an open or resolved
    board (#8011). ``league_futures._page_withheld_outcome_ids`` (#8972) found
    the same gap on league and hub pages; this is that composition, same calls,
    same gates, same order.

    WHAT A READER SAW, 2026-10-23 18:40Z. The Patriots page, a FULL build with
    the screen run to completion, printed ``KXNFLSBMVP-26`` — last season's
    Super Bowl MVP board — as "Drake Maye 26.5%" plus seventeen more legs. Every
    leg was last written 2026-02-04 with a real bid/ask, so none of the six arms
    refuse it; ``/api/futures/479`` serves all 79 legs ``null`` with
    ``prices_withheld: 79`` on #8011 alone.

    Both helpers fail open on a row with no stamp, and ``_fleet_newest_observation``
    skips its single index-only read for any board whose own stamp is recent.
    """
    from app.utils.market_staleness import (
        stale_observation_keys,
        board_touched_at,
        unobserved_board_keys,
    )

    outcomes = getattr(market, "outcomes", None) or []
    observations = [(o.id, getattr(o, "last_updated", None)) for o in outcomes]
    status = getattr(market, "status", None)
    withheld: set[int] = set()
    if status == "open":
        withheld |= stale_observation_keys(observations)
    if status in ("open", "resolved"):
        fleet_obs = (
            await _fleet_newest_observation(db, market)
            if fleet_newest is _UNSET_FLEET
            else fleet_newest
        )
        withheld |= unobserved_board_keys(
            observations,
            board_touched_at=board_touched_at(market),
            fleet_newest_observation=fleet_obs,
            board_has_a_verdict=_board_has_a_verdict(outcomes),
        )
    return withheld


def _withhold_unscreened(by_market: dict[int, dict], ids: list[int]) -> None:
    """Remove every market the price screen was owed and did not judge (#11534)."""
    for mid in ids:
        by_market.pop(mid, None)


def _stored_mirror(rc, keys: ConceptCacheKeys) -> tuple[Any, bool]:
    """The 24h mirror's exact bytes, and whether they hold a COMPLETE answer.

    See `_stored_slot`, which this reads through.
    """
    return _stored_slot(rc, keys.stale)


def _stored_slot(rc, key: str) -> tuple[Any, bool]:
    """One slot's exact bytes, and whether they hold a COMPLETE answer.

    Both halves come from ONE read, and that is the whole point of the function
    (CERT-480 finding 1). The bytes are what the caller hands to
    `publish_mirror_if_unchanged` as its precondition, so the value that was
    JUDGED here and the value that is COMPARED there are guaranteed to be the
    same observation. Re-reading to get the bytes would leave a window between
    the two reads and put the race straight back.

    Read through `read_slot_raw`, never a bare `rc.get` — a payload from a retired
    generation, or one that fails envelope validation, reads as a miss there and
    must read as "no mirror worth protecting" here too. Anything unreadable is
    False, which routes to "write the mirror": the safe direction, because the
    alternative is declining to store the only answer we have. The BYTES are still
    returned in that case, so the conditional write stays anchored to whatever is
    actually sitting in the slot.
    """
    try:
        raw, stored = read_slot_raw(rc, key)
    except Exception:
        return None, False
    if not isinstance(stored, dict):
        return raw, False
    envelope = stored.get(ENVELOPE_FIELD)
    if not isinstance(envelope, dict):
        return raw, False
    return raw, envelope.get("quality") == QUALITY_FULL


def _mirror_is_full(rc, keys: ConceptCacheKeys) -> bool:
    """Is the 24h mirror already holding a COMPLETE answer for this key?

    The predicate on its own, for callers that only want the verdict. A WRITER
    must not use this: by the time it acts on the answer, the answer can be
    false, and that is precisely CERT-480 finding 1. Writers take both halves
    from `_stored_mirror` and let the compare-and-set settle it.
    """
    return _stored_mirror(rc, keys)[1]


def _publish_primary_if_unchanged(
    rc, keys: ConceptCacheKeys, payload: dict, expected: Any
) -> bool:
    """Write the 15-minute primary iff it still holds exactly the bytes `expected`.

    The primary-slot twin of `publish_mirror_if_unchanged`, for the partial
    path only (#2311). `expected` is the `raw` half of `_stored_slot` on
    `keys.primary` — the bytes the caller judged "not full". Fails closed like
    the primitive: a declined write leaves the stored value alone, and a
    missing client is declined there.
    """
    try:
        encoded = encode_payload(payload)
    except Exception:
        logger.warning("prop-families: could not encode primary for %s", keys.primary)
        return False
    return setex_if_unchanged(
        rc, keys.primary, expected, PROP_FAMILIES_PRIMARY_TTL, encoded
    )


async def build_and_cache_prop_families(
    team: Team, db: AsyncSession, cap: int, rc=None, budget_ms: int | None = None
) -> tuple[dict, bool]:
    """Build one team's families, stamp the envelope, write both slots.

    One implementation for the route's cold path and the background refresh, so
    the two cannot drift in WHAT they store or WHERE.

    **An EMPTY build never writes.** The route's degrade path returns an empty
    `families` list on a statement timeout, and that empty list is indistinguishable
    from "this team genuinely has no families" once it is bytes in Redis. Writing
    it would put a timeout artefact behind a 24h mirror — the exact inversion of
    the tier's purpose. It is returned to the caller (a served empty section beats
    a 500) and dropped on the floor.

    🔴 LAT-P145 — THE THREE OUTCOMES, AND WHY A PARTIAL IS ONE OF THEM.
    A build that lost a branch but kept content is not the same event as a build
    that lost everything, and the difference is exactly what made the Giants' page
    slow forever: 27 real markets were fetched, then discarded, then not cached,
    so the next reader paid the same 12 s to be shown the same nothing.

    ==================  ===========================  ===================================
    build               stored                       served
    ==================  ===========================  ===================================
    full                primary + 24h mirror         `quality: full`
    partial, has rows   primary; mirror ONLY if the  `quality: partial`, with
                        stored mirror is not `full`  `quality_reasons` naming the branch
    nothing at all      NOTHING                      empty, no envelope (unchanged)
    ==================  ===========================  ===================================

    The mirror rule is the module's own "an empty build never overwrites a good
    mirror", one notch further out. A partial is worth serving for a TTL and worth
    caching when there is nothing better — it is not worth freezing for 24 hours
    on top of a complete answer that is already there. The primary write is what
    ends the loop; the mirror guard is what stops the fix from costing a warmed
    team its content.
    """
    # #2683: the id is copied BEFORE the build. A branch that times out (or is
    # deferred) rolls the session back, and the rollback expires `team`; every
    # `team.id` below would then lazy-load inside an async session and raise
    # MissingGreenlet — a 500 on the reader path, a silently lost mirror write
    # on the warm path. `build_prop_families` already does this for its own
    # reads (the scalars block above its first branch); this is its caller.
    team_id = int(team.id)
    payload, unusable = await build_prop_families(team, db, cap, budget_ms=budget_ms)
    # Pop the private loss list FIRST and unconditionally — it must not reach
    # Redis or the wire on any path, including the ones that return early.
    quality, reasons = take_build_quality(payload)
    if unusable:
        return payload, True

    keys = prop_families_cache_keys(team_id, _resolve_cap(cap))
    stamped = stamp_envelope(
        payload,
        created_at=datetime.now(timezone.utc),
        # An explicit allowed unknown per the contract: a prop-family answer is a
        # composition over many markets with no single lifecycle event of its own,
        # and claiming a watermark we cannot compute is a fabrication (#1678
        # finding 3).
        lifecycle_watermark=None,
        quality=quality,
        quality_reasons=reasons,
    )

    if quality == QUALITY_FULL:
        write_payload(rc, keys, stamped, primary_ttl=PROP_FAMILIES_PRIMARY_TTL)
        return stamped, False

    if not payload.get("families"):
        # A partial that produced no content is, to a reader, the same blank
        # section a timeout produces — and gotcha #53 says a blank is a response
        # shape, not an absence. Serve it with its envelope so the blankness is
        # attributable, but do not store it.
        logger.warning(
            "prop-families: partial build for team %s produced no families (%s) — "
            "served, not stored",
            team_id, ",".join(reasons),
        )
        return stamped, True

    # 🔴 #2311 — A PARTIAL NEVER REPLACES A FULL PRIMARY. The table's mirror
    # rule covered the 24h slot only, so a partial overwrote the 15-minute one
    # unconditionally. Seahawks, 2026-10-24: a refresh published a
    # full build at 09:41:51Z, a second refresh (37 s, both roster branches
    # timed out) published a partial at 09:44:58Z, and readers lost Season
    # Receiving Yards three minutes into the full build's window. A full primary
    # ends the rebuild loop just as well as a partial does, so declining here
    # costs nothing; the write itself is a compare-and-set against the bytes
    # judged, so a full build landing between the read and the write survives.
    primary_raw, primary_is_full = _stored_slot(rc, keys.primary)
    if primary_is_full:
        logger.info(
            "prop-families: primary for team %s holds a full build — partial "
            "declined to replace it (%s)",
            team_id, ",".join(reasons),
        )
        return stamped, False

    # 🔴 A DEFERRAL IS AN IOU AND AN IOU DOES NOT GET THE 24-HOUR SLOT (CERT-557).
    # The table above was written when the only way to be `partial` was to lose a
    # branch to the database, and for that case it is still right: a timeout
    # partial is the best answer anyone can get, so it is worth the mirror when
    # nothing better is stored. A DEFERRED partial is a different object. Nothing
    # has established that its missing branch is unreachable — a budgeted reader
    # declined to wait for it, to hand the page over in 2.5 s. Freezing that
    # choice into a slot that outlives it by 24 hours converts a courtesy owed to
    # ONE reader into a day of narrowed pages for everyone, and it is precisely
    # the "deferral becomes a permanent narrowing" failure this queue's own
    # docstring promises the background dispatch prevents. So it takes the
    # 15-minute primary — the page stays fast — and leaves the long-lived slot to
    # the unbudgeted completion that is scheduled behind it.
    #
    # A build carrying BOTH a deferral and a timeout is treated as a timeout
    # partial: it contains a fact about the database, not only about our budget.
    if _deferral_reasons(reasons) and not any(
        r.startswith(_REASON_TIMEOUT) for r in reasons
    ):
        _publish_primary_if_unchanged(rc, keys, stamped, primary_raw)
        return stamped, False

    # The primary write is what ends the rebuild loop, so it goes first, and it
    # is withheld only when the primary already holds a full build (above) or
    # changed under us. The mirror is the CONTESTED slot: it is settled
    # separately, by a compare-and-set against the very bytes the read above
    # judged, so that a complete build landing in between cannot be overwritten
    # (CERT-480 finding 1).
    mirror_raw, mirror_is_full = _stored_mirror(rc, keys)
    _publish_primary_if_unchanged(rc, keys, stamped, primary_raw)
    if not mirror_is_full and not publish_mirror_if_unchanged(
        rc, keys, stamped, mirror_raw
    ):
        # Somebody published to this key between the read and the write. On this
        # path that is a COMPLETE build racing a partial, and LOSING that race is
        # the correct outcome, not an error — so the response is unaffected.
        # Logged at info because it is this fix's only observable footprint: it
        # should be rare, and a flood of it means same-key cold builds have
        # stopped being single-flighted.
        logger.info(
            "prop-families: mirror for team %s changed under a partial build — "
            "declined to publish (%s)",
            team_id, ",".join(reasons),
        )
    return stamped, False


@router.get("/{identifier}/prop-families")
async def get_team_prop_families(
    identifier: str,
    limit: int = 400,
    db: AsyncSession = Depends(get_db),
):
    """Detect and return prop families over a team's futures/prop markets.

    Response shape::

        {
          "team": {"id": int, "name": str, "slug": str | None},
          "families": [ {family_key, label, entity_count, sources, rows: [...]}, ... ],
          "total_families": int,
          # #2311, only when the team has a roster: roster names searched of
          # how many exist (the cap is _MAX_ROSTER_PATTERNS).
          "roster_search": {"searched": int, "total": int, "truncated": bool},
          "cache": {...},   # LAT-P138: the envelope contract, additive. Carries
                            # `availability` ("live" | "stale_ok") and
                            # `created_at` — the age of the CONTENT, not of the
                            # read, so a mirror serve declares itself.
        }

    The one shape that does NOT carry `cache` is the build that lost EVERY branch:
    it is served (an empty section beats a 500) and is deliberately neither
    stamped nor stored, so a consumer can tell a real empty answer from a
    timeout's by the envelope's absence.

    LAT-P145: a build that lost SOME branches does carry the envelope, with
    `quality: "partial"` and `quality_reasons` naming the branch that expired
    (e.g. `["branch_timeout:outcome_name"]`). That is the shape an NFL team page
    returns today while the season is more than a fortnight out — and it is
    cached, so it is paid for once rather than by every reader.

    LAT-P164: a cold build is BUDGETED, so `quality_reasons` may also carry
    `branch_deferred:<name>` — a branch this reader was not asked to wait for.
    Any such build schedules the same single-flight rebuild a mirror serve does,
    which runs unbudgeted and publishes the complete answer for everyone after.
    Without that dispatch the deferral would not be a deferral: it would be a
    silent, permanent narrowing of the page for one primary TTL at a time.
    """
    team = await resolve_team(db, identifier)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    # #2683: a scalar, read while `team` is live — the inline build below can
    # roll the session back and expire it (see `build_and_cache_prop_families`).
    team_id = int(team.id)
    cap = _resolve_cap(limit)
    keys = prop_families_cache_keys(team_id, cap)
    rc = get_client()

    # 1. A live hit inside the primary TTL.
    #
    #    🔴 AND A LIVE HIT IS NOT AUTOMATICALLY A COMPLETE ANSWER (CERT-557). This
    #    return used to be unconditional, which is what turned a deferral into a
    #    loss: the cold build wrote a partial to the primary and dispatched the
    #    completion, the completion could itself fall short, and every reader for
    #    the next fifteen minutes hit THIS line and went home — the one path that
    #    inspects quality is the one path a warm reader never reaches. The content
    #    was missing, nothing was scheduled, and nothing said so.
    #
    #    So a live hit that carries an IOU takes this window's one completion
    #    attempt (`_claim_completion_attempt`) before it returns. It is two Redis
    #    round-trips on a path already doing one, it is bounded to a single
    #    unbudgeted build per key per TTL, and it never changes what this reader
    #    is served or when — the payload is returned either way.
    primary = read_slot(rc, keys.primary)
    if primary is not None:
        _quality, _reasons = envelope_quality(primary)
        if (
            _quality != QUALITY_FULL
            and _deferral_reasons(_reasons)
            and _claim_completion_attempt(rc, keys)
        ):
            _schedule_refresh(rc, keys, team_id, cap)
        return with_availability(primary, AVAILABILITY_LIVE)

    # 2. A miss serves the 24h mirror and schedules ONE rebuild behind it. This
    #    is the whole ship: a rebuild here is 2.6-16.8 s of database time, and
    #    before this tier existed every reader paid one.
    stale = read_slot(rc, keys.stale)
    if stale is not None:
        _schedule_refresh(rc, keys, team_id, cap)
        return with_availability(stale, AVAILABILITY_STALE_OK)

    # 3. Nothing usable cached — build inline. A cold miss must still SERVE, so
    #    this path stays synchronous and is never gated on the refresh task.
    #
    #    LAT-P164: and it is BUDGETED, because this is the only path on which a
    #    person is holding a blank section open while Postgres works. It is the
    #    path the ring caught nine times in 24 h, six of them at 12.4-13.0 s.
    payload, degraded = await build_and_cache_prop_families(
        team, db, cap, rc, budget_ms=_READER_BUDGET_MS
    )

    # LAT-P164: a budgeted build that did not get everything hands the rest to
    # the background. This is the SAME single-flight dispatch step 2 makes, for
    # the same reason, and it is what makes a deferral a WAIT rather than a LOSS:
    # the rebuild runs unbudgeted and publishes the complete answer for every
    # reader after this one. It covers the `degraded` case too — a build that
    # got nothing is the case that most needs somebody to try again — which is
    # why it is computed from the envelope BEFORE that branch returns.
    #
    # CERT-557: this reads the envelope through `envelope_quality`, the same
    # function the refresh task now uses, so the dispatcher and the destination
    # cannot form different opinions about what the build achieved. It is NOT
    # gated on `_claim_completion_attempt`: a cold build is already the rare path
    # (nothing cached at all), it is the moment the deferral is INCURRED rather
    # than merely observed, and gating it would let the marker left by a previous
    # window suppress the only dispatch this build gets.
    _quality, _ = envelope_quality(payload)
    if _quality != QUALITY_FULL:
        _schedule_refresh(rc, keys, team_id, cap)

    if degraded:
        # Re-read the mirror rather than trusting step 2: a concurrent refresh may
        # have landed one while we were building. A real snapshot beats a timeout's
        # empty page.
        rescued = read_slot(rc, keys.stale)
        if rescued is not None:
            logger.warning(
                "prop-families: build degraded for team %s — serving stale", team_id
            )
            return with_availability(rescued, AVAILABILITY_STALE_OK)
        return payload

    return with_availability(payload, AVAILABILITY_LIVE)
