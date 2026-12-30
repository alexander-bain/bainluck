"""
Backfill is_winner on FuturesOutcome from settlement data.

Risk mitigations:
1. Incremental: only processes markets where is_winner is still default (false) and
   no outcome has is_winner=true. Skips already-backfilled markets.
2. Batched Kalshi fetch: processes 200 events at a time, commits per batch. No
   loading 130K events into memory. Caps at configurable limit per run.
3. Dry-run first: logs what WOULD change without writing, to verify ticker matching.
4. Ticker mismatch logging: tracks not-found tickers so we can see the pattern.
5. Polymarket uses current_probability but only on fully-resolved markets (all
   outcomes at 0 or 1). This IS the settlement price, not an inference.
"""

import asyncio
import json
import logging
import math
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from time import monotonic

from sqlalchemy import select, update, text, func, or_

from app.models import FuturesMarket, FuturesOutcome
from app.tasks.base import (
    get_task_session,
    open_task_session_with_idle_timeout,
    tag_task_session,
)
from app.utils import kalshi_market_status as kms
from app.utils.calibration_closing_line import (
    closing_line_boundary_sql,
    closing_line_lateral_sql,
)
from app.utils.kalshi_archive_forecast import KALSHI_ARCHIVE_FORECAST_ENABLED  # #683
from app.utils.kalshi_empty_book import lone_ask_on_empty_book_sql
from app.utils.polymarket_empty_book import empty_polymarket_book_sql  # #9083
from app.utils.prediction_market_matching import (
    COMBAT_FIGHT_WINNER_PREFIXES,
    OTHER_MATCH_WINNER_PREFIXES,
    TENNIS_MATCH_WINNER_PREFIXES,
)
from app.utils.resolution_authority import (
    AUTHORITATIVE_SOURCES_SQL,
    GUESS_FAMILY_SOURCES_SQL,
    OVERWRITABLE_WINNER_SOURCES_SQL,
    PRICE_CROWN_PROTECTED_SOURCES_SQL,
    price_crown_protected_sql,
    SINGLE_WINNER_GUESS_SOURCES_SQL,
)
from app.utils.kalshi_fabricated_loss import RETRACTION_SOURCE
from app.utils.kalshi_retention import PROVABLY_PURGED_AGE_DAYS
from app.utils.box_score_capture import box_is_live_capture
from app.utils.datagolf_ids import (  # #13985
    DataGolfId,
    datagolf_id,
    parse_datagolf_id,
    pick_edition,
)
from app.utils.price_change_stamp import price_changed_at_value
from app.utils.soccer_three_way import (  # #1011
    SOCCER_THREE_WAY_CONTRACT,
    SOCCER_THREE_WAY_CONTRACT_KEY,
    SOCCER_THREE_WAY_PARAMS,
    is_soccer_key,
)
from app.utils.polymarket_settlement_scan import (  # #6564 / #11953
    NO_RESULT_OPEN,
    NO_RESULT_VOID,
    venue_no_result_reason,
)
from app.utils.settled_price import (
    SETTLED_NO_PRICE,
    SETTLED_YES_PRICE,
    settled_price_set_sql,
    settled_price_values,
    ungraded_settlement_withdraw_sql,
)
from app.utils.winner_field_coherence import (
    DUPLICATE_CONDITION_LEG_SQL,
    INCOHERENT_FIELD_HAVING_SQL,
    IS_DUPLICATE_CONDITION_LEG_SQL,
)

logger = logging.getLogger(__name__)

#: The per-leg authority guard for the crowners that stamp `game_score` (#8132's
#: +6h survival read, 2026-09-23 10:06Z).
#:
#: #8132's first pass guarded the three PRICE-derived crowners and stopped there,
#: because those were the three the issue had traced. Six hours after the 56-row
#: repair applied, the 46 legs it stamped `clean_resolution`→`api_settlement` and
#: `ungradeable_result` held — and the 10 it stamped over a prior `game_score`
#: were all back at `game_score / is_winner = true`, rewritten by the 09:45Z pass
#: at 09:45:47Z and 09:46:06Z. Every leg of both boards moved in one statement:
#: the whole-market re-grade signature of `_resolve_kalshi_spread_total_from_scores`.
#:
#: The SCORE-derived crowners are the same shape of hole. Their candidate scan is
#: `HAVING SUM(CASE WHEN fo.is_winner AND fo.resolution_source NOT IN (overwritable)
#: ...) = 0`, and a retraction is `is_winner = false`, so it contributes 0 to the
#: SUM and the board stays eligible; the UPDATE then writes the leg with no clause
#: asking what that leg's grade already says. `api_settlement` is tier 3 and
#: `game_score` is tier 2, so the write is a downgrade `is_downgrade` forbids,
#: executed by SQL that never consults it — identical to the price-crowner defect,
#: reached by a different route.
#:
#: Measured on the repaired cohort: of the 56 legs, 43 were structurally ineligible
#: (no `event_id`, or an event with no scores) and 3 were saved by the grader's own
#: question refusals (`_market_period`, `_score_gradeable_family`). Of the 10 the
#: guard was actually tested on, it protected 0.
#:
#: `game_score` is not itself a member of the protected set, so the subtraction is
#: a no-op here; the per-writer helper is used anyway so every crowner in this
#: module reads the same way and a future move of `game_score` up the ladder
#: cannot silently freeze this pass against its own rows.
_GAME_SCORE_LEG_GUARD_SQL = price_crown_protected_sql("game_score")


#: #4057: HOW MUCH OF THE KALSHI SETTLEMENT SWEEP IS RESERVED FOR WHAT JUST SETTLED.
#:
#: The sweep below walks `external_id ASC` from a Redis cursor, 2,000 tickers a
#: cycle, 4 cycles a day. Measured on production 2026-09-10 11:05Z, the population
#: matching its own predicate is **71,389 distinct event tickers** — one full wrap
#: is ~8.9 days. A market that settles BELOW the cursor's current position is
#: therefore not asked about at the next cycle; it waits for the wrap. That is
#: roughly half of everything that settles.
#:
#: Case in point, same measurement: the 03:45Z cycle wrote `api_settlement` for
#: tickers spanning `KXATPCHALLENGERMATCH-26SEP08CARRIT` ->
#: `KXMLBHRR-26SEP091610WSHSD`, and `KXMLBHIT-26SEP092210CINLAD` ("Cincinnati vs
#: Los Angeles D: Hits", 18 outcomes, 17 priced) sorts INSIDE that span but settled
#: at 05:04Z — after the cursor had gone past. At 11:08Z Kalshi's own
#: `GET /events/KXMLBHIT-26SEP092210CINLAD?with_nested_markets=true` returned 66
#: markets, `status: finalized`, per-leg `result` yes/no. Six hours after the venue
#: finalized it, the reader saw a settled market with no result — not because a
#: grader failed, but because no grader looked.
#:
#: The residue has the shape the mechanism predicts: NULL-`is_winner` resolved
#: Kalshi outcomes DECAY with age (152 on 2026-08-27, 2,184 on 08-31, 8,499 on
#: 09-09), which is what a ~9-day wrap does and not what a broken grader does.
#:
#: So the cycle's ticker budget is SPLIT, and the two bands have SEPARATE budgets
#: (gotcha #34: one counter shared between two bands lets the first starve the
#: second). The split is bounded by the caller's `limit`, never added to it —
#: `backfill_winners` is a task that already dies on its budget (#4740), and a
#: reach fix that buys reach with wall-clock would just move the death.
#: The recency signal is `COALESCE(settled_at, resolution_date)`, and the COALESCE
#: is load-bearing in BOTH directions. `settled_at` is the observation ("status
#: became resolved at"), `resolution_date` is only a SCHEDULE (max close_time).
#: Measured on production 2026-09-10 11:35Z: of the 37,190 Kalshi markets observed
#: settling in the last 3 days, **29,556 (79%) carry a resolution_date older than
#: 3 days or none at all** — a schedule-only window would miss four settlements in
#: five. And `settled_at` is NULL and NEVER backfilled for every row that resolved
#: before the column shipped (earliest stamp: 2026-09-07 08:15Z), so a
#: settled_at-only window would have been blind for its first days. The union is
#: the reach; the cap keeps it cheap.
_FRESH_SETTLEMENT_FLOOR_DAYS = 3
#: Both bounds, per gotcha #41: a floor AND an ordering. The window is two-sided on
#: purpose — `resolution_date` can be in the FUTURE on a market Kalshi has already
#: settled (#2644's field mechanism), and newest-first ordering would let one
#: future-dated row sit at the head of the band forever. Those fall to the tail
#: sweep, which does not care what the date says.
_FRESH_SETTLEMENT_MAX_TICKERS = 400
_FRESH_SETTLEMENT_MAX_SHARE = 0.2

#: #6012 — THE SENTENCE ABOVE ("those fall to the tail sweep") IS NOT TRUE FOR AN
#: OPEN MARKET, AND THAT IS THIS BAND'S WHOLE REASON TO EXIST. Both bands below
#: require `fm.status = 'resolved'`. The same #2644 field mechanism that puts a
#: future `resolution_date` on an already-settled market ALSO leaves our row at
#: `status='open'` until the settled-events sweep's per-series cursor (gotcha #33,
#: `kalshi.py` Phase 1) happens to reach that series. A market that is BOTH
#: future-dated AND still open is therefore invisible to the recency band (by
#: date) and to the tail band (by status) — the retraction the design calls
#: "reversible by evidence" never gets the evidence, because nobody asks.
#:
#: MEASURED ON PRODUCTION 2026-09-14 03:50-04:05Z, the specimen that named it:
#: Kalshi finalized all 48 legs of `KXATP-26USO` (US Open Men's Singles Winner) at
#: 22:00:08Z with `KXATP-26USO-ZVE` = `result: yes`. Six hours later our row still
#: read `status='open'`, and Alexander Zverev — the champion — sat at
#: `current_probability=0.995, is_winner=FALSE, resolution_source='ungradeable_result'`.
#: Same story on `KXATPWTA-26USO` (the Exacta), where the winning pair printed 84%
#: on the men's-final event page (#6012, seen by ux/1243).
#:
#: Licensed by the invariant that is already in the tree, not a new one:
#: `can_write_winner()` lets a TIER-3 source assert a winner "regardless of market
#: status … self-justifying (the venue said so)", and `api_settlement` over
#: `ungradeable_result` is tier 3 over tier 1 — an UPGRADE, so `is_downgrade()` is
#: False. Nothing here writes a grade; this picks WHICH tickers get asked.
#:
#: Its budget is its OWN and is never taken from the two bands below (gotcha #34:
#: one counter shared across a series loop starves the later members). The window
#: is two-sided per gotcha #41 — the same floor as the recency band, plus a short
#: future reach for markets closing early. Measured population inside that window
#: on 2026-09-14 04:05Z: **23 tickers**, so the cap is headroom, not a throttle.
#:
#: AMENDED 2026-09-14 08:45Z, AND THE AMENDMENT IS THE INTERESTING PART. The band
#: shipped keyed on `fm.status <> 'resolved'`, and **at 08:15:13Z it aged out of
#: the two specimens it was written for, five hours after it was written.** The
#: resolution-window sweep (CAL-P1019 / #2722) flipped BOTH `KXATP-26USO` and
#: `KXATPWTA-26USO` to `status='resolved'` in one statement — identical
#: `settled_at` on both rows — writing status and no grade, exactly as designed.
#: So the status half of the diagnosis fixed itself while the GRADE half, which is
#: what a reader sees, did not: 48 legs, 0 winners, and Alexander Zverev still
#: `is_winner=false / ungradeable_result` against a venue that reads
#: `status=finalized, result='yes'` (read at Kalshi 08:35Z, notice 26/27).
#:
#: `status` was never the property this band is about. The property is **"no other
#: band will ask"**, and that is decidable from the legs alone: the recency band
#: needs a leg that is neither authoritative NOR `ungradeable_result`, so a market
#: whose every leg is one or the other is invisible to it whatever its status says.
#: That is now the clause. It is complementary BY CONSTRUCTION rather than by
#: coincidence, so the two bands cannot both spend a venue call on one ticker
#: (gotcha #34 again), and the trapdoor cannot reopen from a status write.
#:
#: MEASURED ON PRODUCTION 2026-09-14 08:38-08:44Z, every variant of the predicate,
#: because the first correction was wrong in an instructive way:
#:
#:   * as shipped (`status <> 'resolved'`)            — **21** tickers
#:   * status clause simply DELETED                   — **59**
#:   * leg clause alone ("band 1 has a leg for it")   — **45**, and BROKEN: band 1
#:     also requires `status = 'resolved'`, so every OPEN market carrying an
#:     ordinary ungraded leg fell out of this band without falling into that one.
#:     Caught on the corpus row `TTT-26SEP15`, which is exactly that shape.
#:   * BOTH of band 1's gates, which is what shipped — **53**: the original 21 open
#:     rows unchanged, plus 32 resolved rows no band could see. Strictly additive.
#:
#: `KXATP-26USO` is rank **31 of 53** by `resolution_date ASC`, so the ship is
#: inside the budget either way. `KXATPWTA-26USO` correctly drops OUT: it carries
#: one null-source leg (`KXATPWTA-26USO-KHAGAU`), so the recency band can see it
#: and will.
#:
#: The cap moves 50 → 100 for one reason: at 53 it had started to BIND, and three
#: real reader-facing markets (`KXEMMY*`, `KXENDORSEMAMDANI-26SEP15`) were the ones
#: being dropped. "Headroom, not a throttle" is a claim this constant has to keep
#: earning; the cost of keeping it is at most 100 `GET /events/{ticker}` on a band
#: that only ever fires for markets nobody else asks about.
_EARLY_SETTLED_MAX_TICKERS = 100
_EARLY_SETTLED_FUTURE_DAYS = 2

#: #7857 — BAND 4's budget, and it is a CURSOR budget, not a cap on the population.
#:
#: Band 3 bounds itself to `resolution_date <= NOW() + _EARLY_SETTLED_FUTURE_DAYS`,
#: which reads "the venue settled this at about the time it said it would". A
#: market the venue decides YEARS early fails that gate by its own end date, and
#: the band whose entire name is "early settled" is the one that cannot see it.
#: Measured on production 2026-09-21 with the SHIPPED band-3 clause, specimen
#: `FEDHIKE` (market 112815, "Next Fed rate hike?"): every band-3 gate passes
#: except the ceiling, which it misses by **466 days**.
#:
#: WHY THIS IS A SEPARATE BAND WITH A SEPARATE BUDGET RATHER THAN A WIDER CEILING
#: — the same reason band 3 is separate from bands 1-2 (gotcha #34). Band 3 is
#: ALREADY AT ITS CAP: 1,485 tickers eligible against 100 slots, and its queue
#: head sits on the window FLOOR (2026-09-19 03:55Z, an 8h45m slice of a 3-day
#: window). Lifting the ceiling would add ~1,189 future-dated tickers to the SAME
#: `resolution_date ASC` ordering, where a 2028-dated ladder sorts behind all of
#: them. The widening would have been INERT for the specimen that motivated it.
#:
#: WHY A CURSOR AND NOT `ORDER BY resolution_date ASC` — a fixed LIMIT over a
#: stable ordering asks about the SAME first N rows every cycle. A market only
#: leaves this population when a leg is graded a WINNER, so a head of rows the
#: venue has settled only NOes (a ladder whose deciding rung is years out) is
#: permanent, and everything behind it starves for ever. Band 2 solved exactly
#: this for the 71k-ticker tail with an alphabetical cursor; this is that pattern,
#: with its OWN Redis key so it can never move band 2's.
#:
#: 50 and not 100: at 48 cycles/day (the half-hourly fast lane runs this band too)
#: a cursor sweeps the whole 1,189 in ~12 h, so the budget buys latency, not
#: reach — and the cost is a fixed 50 `GET /events/{ticker}` per cycle whatever
#: the population does.
_EARLY_SETTLED_LONGDATED_MAX_TICKERS = 50

#: Band 4's cursor key. Its OWN, never band 2's
#: (`bainluck:kalshi_winner_backfill_cursor`): the two bands walk different
#: populations in the same alphabet, so one key would have each band skipping
#: every ticker the other had just passed (gotcha #34).
_LONGDATED_CURSOR_KEY = "bainluck:kalshi_winner_longdated_cursor"


def _read_longdated_cursor(rc) -> str:
    """Band 4's cursor, decoded. Redis hands back bytes or str depending on the
    client, and an absent key is the empty cursor — i.e. start of the alphabet,
    which is the correct cold-start and the correct post-wrap state alike."""
    raw = rc.get(_LONGDATED_CURSOR_KEY)
    return raw.decode() if isinstance(raw, bytes) else (raw or "")


#: Band 5's budget (#7870). 50, the same as band 4, and the arithmetic is the
#: reason rather than the symmetry: the population is **736 tickers** (measured
#: 2026-09-21), so 50 a cycle at 48 cycles/day sweeps the whole of it in ~15
#: cycles, about 7.5 hours, and the cost is a fixed 50 `GET /events/{ticker}`
#: per cycle whatever the population does.
_STATUS_SYNC_MAX_TICKERS = 50

#: Band 5's cursor key. Its OWN, for gotcha #34's reason — three bands now walk
#: the same alphabet over different populations, and a shared key would have
#: each one skipping every ticker the others had just passed.
_STATUS_SYNC_CURSOR_KEY = "bainluck:kalshi_winner_status_sync_cursor"


def _read_status_sync_cursor(rc) -> str:
    """Band 5's cursor, decoded. Same contract as `_read_longdated_cursor`."""
    raw = rc.get(_STATUS_SYNC_CURSOR_KEY)
    return raw.decode() if isinstance(raw, bytes) else (raw or "")


#: Band 6's budget (#7000). 50, the same as bands 4 and 5, for the same reason:
#: the cost is a fixed 50 `GET /events/{ticker}` per cycle whatever the
#: population does. MEASURED 2026-09-30 08:4xZ: **3,816** open Kalshi markets
#: whose every leg is a retraction carry a `resolution_date` more than two days
#: out, so at ~52 cycles a day one wrap is about a day and a half.
_RETRACTED_OPEN_MAX_TICKERS = 50

#: Band 6's cursor key. Its OWN, for gotcha #34's reason — four bands now walk
#: the same alphabet over different populations.
_RETRACTED_OPEN_CURSOR_KEY = "bainluck:kalshi_winner_retracted_open_cursor"


def _read_retracted_open_cursor(rc) -> str:
    """Band 6's cursor, decoded. Same contract as `_read_longdated_cursor`."""
    raw = rc.get(_RETRACTED_OPEN_CURSOR_KEY)
    return raw.decode() if isinstance(raw, bytes) else (raw or "")


#: #1853 — BAND 7: A NEVER-GRADED MARKET IS ASKED ABOUT BEFORE KALSHI FORGETS IT.
#:
#: Bands 1 and 2 between them cover every resolved Kalshi market still lacking an
#: authoritative grade, and neither knows how OLD one is. Band 1 stops at
#: `_FRESH_SETTLEMENT_FLOOR_DAYS`; band 2 is alphabetical. And band 2's population
#: only grows at its old end: a market past the purge bound can never be answered
#: (`kalshi_retention`, gotcha #35), so it never leaves, and the wrap lengthens with
#: every week that passes (71,389 tickers, a ~8.9-day wrap, measured 2026-09-10).
#: A never-graded market — one with a leg no grader has ever touched
#: (`resolution_source IS NULL`), sitting on the column DEFAULT `is_winner=false`
#: that a reader sees as "Lost" — waits its alphabetical turn whether it settled last week or is a day
#: from the purge. Past the purge nobody can ever prove its result (#1853's census:
#: 12,852 such outcomes already NOT-PROVABLE, every one of them with zero winners).
#:
#: Gotcha #41's two bounds, over exactly that cohort:
#:   * a FLOOR AND A CEILING — venue settlement older than band 1's floor and
#:     younger than `PROVABLY_PURGED_AGE_DAYS`, the skip-work horizon (the UPPER
#:     observed purge bound — fail-open, per `kalshi_retention`: only a market that
#:     is provably gone is left out). The window LEAVES NOTHING BEHIND: every row
#:     it excludes is still in band 2, which has no window at all;
#:   * OLDEST FIRST — the market nearest its purge is asked about first.
#:
#: WHY A CURSOR AND NOT `ORDER BY age ASC LIMIT n` — band 4's reason. A market the
#: venue cannot grade (no markets, a scalar, no result) stays in this population,
#: so a bare oldest-first LIMIT would ask about the SAME oldest rows every cycle
#: and starve everything behind them. The cursor walks oldest -> youngest on
#: `(venue age, ticker)` and wraps when a batch comes back short, so every member
#: is asked once per wrap and each wrap starts at the purge edge.
#:
#: WHY THE AGE IS `LEAST(settled_at, resolution_date)` — band 1's ordering finding
#: (#1121): `settled_at` is OUR observation stamp, and a catch-up sweep that finally
#: reaches a five-week-old market writes `settled_at = now`. The earlier of the two
#: is the best stored estimate of when the VENUE settled, which is the clock the
#: purge runs on. Postgres `LEAST` ignores NULLs, so a one-column row keeps its one
#: column; a row with neither is not placeable and stays band 2's.
#:
#: BUDGET: CARVED OUT OF THE TAIL, NEVER ADDED (`_settlement_band_budgets`). The
#: cycle asks the venue about exactly as many tickers as before, so the phase's
#: wall (#4740) is unchanged. 200 of the omnibus's 2,000 — 800 lookups a day —
#: so band 2 keeps 1,400. Omnibus only: the half-hourly fast lane exists for what a
#: reader is looking at now, and 48 cycles a day of these lookups is inside no
#: existing budget.
#:
#: SAFE FOR THE REASON #6981 STATES FOR BAND 1: THIS WIDENS NO POPULATION. Every
#: member (resolved, a NULL-source leg) already satisfies band 2's `EXISTS`, and
#: its ticker flows through the identical writer — `kms.gradeable_winner`'s
#: three-state refusal (no result, void, scalar, a `closed` market's stray value
#: are never a loss) and the `clean_resolution` fallback's guards. What changes is
#: WHEN a market is asked about, never WHETHER or WHAT is written.
_EXPIRING_UNGRADED_MAX_TICKERS = 200
_EXPIRING_UNGRADED_MAX_SHARE = 0.1
_EXPIRING_UNGRADED_FLOOR_DAYS = _FRESH_SETTLEMENT_FLOOR_DAYS
_EXPIRING_UNGRADED_PURGE_DAYS = PROVABLY_PURGED_AGE_DAYS

#: Band 7's cursor key. Its OWN, for gotcha #34's reason. Unlike bands 2 and 4-6 it
#: is a `(venue age, ticker)` keyset, not a ticker: the walk is in age order.
_EXPIRING_UNGRADED_CURSOR_KEY = "bainluck:kalshi_winner_expiring_ungraded_cursor"


def _encode_expiring_cursor(age_key: datetime, ticker: str) -> str:
    return f"{age_key.isoformat()}|{ticker}"


def _decode_expiring_cursor(raw) -> tuple[datetime, str] | None:
    """Band 7's cursor, decoded. Absent or unreadable is the cold cursor (None):
    start at the purge edge, which is the correct cold-start and post-wrap state."""
    if isinstance(raw, bytes):
        raw = raw.decode()
    if not raw or "|" not in raw:
        return None
    age_iso, ticker = raw.split("|", 1)
    try:
        age_key = datetime.fromisoformat(age_iso)
    except ValueError:
        return None
    if age_key.tzinfo is None:
        age_key = age_key.replace(tzinfo=timezone.utc)
    return age_key, ticker


def _settlement_band_budgets(limit: int) -> tuple[int, int, int]:
    """Split a cycle's ticker budget into (band 1, band 7, band 2).

    #1853. Band 1's slice is `_fresh_settlement_budget`'s, untouched, so the fast
    lane asks about exactly the tickers it always did. Band 7 is carved out of
    what remained for the tail, and the tail always keeps at least one slot: an
    empty tail SELECT is band 2's wrap signal, and a split that left it nothing
    would reset the alphabetical walk every cycle. The three always sum to
    `limit`, so the cycle's cost is unchanged by construction.
    """
    fresh, rest = _fresh_settlement_budget(limit)
    if rest <= 1:
        return fresh, 0, rest
    expiring = min(
        _EXPIRING_UNGRADED_MAX_TICKERS,
        int(limit * _EXPIRING_UNGRADED_MAX_SHARE),
        rest - 1,
    )
    return fresh, expiring, rest - expiring


def _fresh_settlement_budget(limit: int) -> tuple[int, int]:
    """Split a cycle's ticker budget into (recency band, alphabetical tail band).

    #4057. One rule in one place, so the two bands can never be re-derived apart:
    the recency band takes at most `_FRESH_SETTLEMENT_MAX_TICKERS` and at most
    `_FRESH_SETTLEMENT_MAX_SHARE` of the cycle, and the tail takes the REST — the
    two always sum to exactly `limit`, so the sweep's cost per cycle is unchanged
    by construction rather than by inspection.

    #1853: the REST is now split again by `_settlement_band_budgets` — band 7
    takes its slice from it and band 2's statement gets what is left. This
    function's own answer (band 1's slice) is unchanged.
    """
    if limit <= 1:
        return 0, max(limit, 0)
    fresh = min(_FRESH_SETTLEMENT_MAX_TICKERS, int(limit * _FRESH_SETTLEMENT_MAX_SHARE))
    fresh = max(fresh, 1)
    return fresh, limit - fresh


#: #4057 — the half-hourly grader's short memory of events that had nothing new.
#: Band 1 is "the newest 400 settled events with a leg still ungraded", for three
#: days, so an event with a leg Kalshi never answers kept its place in every run:
#: all 170 runs in a row hit the 400, one of them re-reading 9,080 unchanged
#: outcomes to grade 182, while newer results waited behind them. An event that
#: was read and gave nothing now rests, and its place goes to the next one.
#: ``{event ticker: unix time it may be asked again}``, in one Redis key. Losing
#: it costs one run of the old behaviour and never a grade.
_FRESH_RESTING_KEY = "bainluck:kalshi_fresh_grades:resting"
#: The venue has declared every market of the event (or no longer lists any):
#: asking again soon cannot help.
_FRESH_REST_FINAL_S = 3 * 3600
#: A market of the event is still trading: miss one half-hourly run, no more.
_FRESH_REST_OPEN_S = 50 * 60


def _fresh_rest_seconds(markets: list[dict]) -> int | None:
    """How long an event that gave nothing new rests; ``None`` is not at all.

    ``closed`` is the state of a game that has just ended: trading is over and the
    result is due any minute. ``all_terminal`` counts it as over (that is about our
    status column, #1818), so it cannot be the test here: such an event would rest
    for hours while a reader waits for the result. It is asked on every run.
    """
    states = {str(m.get("status") or "").lower() for m in markets}
    if states <= kms.RESULT_CARRYING_STATUSES | {"settled"}:
        return _FRESH_REST_FINAL_S
    if "closed" in states:
        return None
    return _FRESH_REST_OPEN_S


def _load_resting_events(rc, now: float) -> dict[str, float]:
    """Events still resting at ``now``. Anything unreadable means nobody rests."""
    try:
        raw = rc.get(_FRESH_RESTING_KEY)
        held = json.loads(raw) if raw else {}
        return {t: float(u) for t, u in held.items() if float(u) > now}
    except Exception as e:  # noqa: BLE001 — a lost memory must not stop grading
        logger.warning("Kalshi winner backfill: resting events unreadable: %s", e)
        return {}


def _save_resting_events(
    rc, resting: dict[str, float], quiet: dict[str, int], now: float
) -> None:
    """Add this run's quiet events (``ticker -> seconds to rest``) and store."""
    merged = {**resting, **{t: now + rest for t, rest in quiet.items()}}
    if not merged:
        return
    try:
        rc.setex(_FRESH_RESTING_KEY, _FRESH_REST_FINAL_S, json.dumps(merged))
    except Exception as e:  # noqa: BLE001
        logger.warning("Kalshi winner backfill: resting events not saved: %s", e)


async def _select_kalshi_settlement_tickers(
    session,
    limit: int,
    cursor: str,
    *,
    include_tail: bool = True,
    resting: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Pick this cycle's Kalshi event tickers: (just-settled band, tail band).

    #4057. Lives apart from `_backfill_kalshi_winners` for one reason: WHICH rows
    a cycle asks the venue about is decided by these two WHERE clauses and by
    nothing else, so they have to be executable by a test against a real server
    (`tests/integration/test_kalshi_settlement_recency_band_pg.py`). A fake
    session answering "any statement mentioning futures_markets" with a canned
    list agrees with itself and proves none of them.

    The bands are returned SEPARATELY, never pre-merged: the caller advances the
    Redis cursor from the tail band alone.

    `include_tail=False` (#1121 residual) asks for the recency band ALONE, for the
    half-hourly fast lane that grades a finished game while a reader is still on
    its page. The fresh budget is computed from the SAME `_fresh_settlement_budget`
    call either way, so the fast lane asks about EXACTLY the tickers the 6-hourly
    omnibus would have asked about — the same rows, sooner, never different rows.
    The tail statement is not merely discarded, it is NOT RUN: it is the expensive
    half (a 71k-ticker alphabetical walk) and the cheap half is the whole point.

    `resting` (#4057) are events the half-hourly lane read lately to no effect.
    They are left out BEFORE the limit, so the band is filled by the events behind
    them. Only that lane passes any; membership and order are otherwise unchanged.
    """
    # #1853: band 7's slice comes out of the tail's, so this statement's LIMIT is
    # what the three-way split leaves it. Band 1's slice is unchanged.
    fresh_limit, _expiring_limit, tail_limit = _settlement_band_budgets(limit)

    # BAND 1 — what settled since the last cycle, newest first. Bounded on BOTH
    # sides of now (`_FRESH_SETTLEMENT_FLOOR_DAYS`) and restricted to markets with
    # AT LEAST ONE LEG STILL LACKING AN AUTHORITATIVE GRADE, which is exactly what
    # a reader sees as "settled, no result". Legs already carrying
    # `ungradeable_result` are excluded: that is #1852's RETRACTION — the venue
    # declared a `scalar`/empty result and we took the fabricated loss back out —
    # so it is a decision, not a gap, and leaving it in would clog this band with
    # markets no cycle can ever grade.
    #
    # #6981 — WHY MEMBERSHIP IS NOT `NOT EXISTS (… fo.is_winner IS TRUE)`. Until
    # now it was, and that read "this market has no winner" as a proxy for the
    # sentence above. The proxy holds for a two-sided market and FAILS for a FIELD
    # market, where one winner and twenty losers are twenty-one separate venue
    # contracts that settle at DIFFERENT TIMES. The winner settles FIRST — the
    # instant the first touchdown is scored — and its grade is then the very thing
    # that evicts the market from this band, at exactly the moment the remaining
    # legs become gradeable. The market fell to band 2's ~9-11 day alphabetical
    # wrap with a graded winner sitting above priced losers on the page.
    #
    # MEASURED on production 2026-09-18 16:20-16:25Z, the specimen that named it:
    # last night's Bills 41 - Lions 31 (event 14638444, final 03:30Z). Kalshi had
    # all FIVE of its prop event tickers `finalized` with per-leg results — 151
    # markets, `KXNFLREC-26SEP17DETBUF` alone carrying 38 `yes` — while we held 36
    # grades of 151. Fifteen hours after the whistle the page printed `Josh Allen
    # Won` above eighteen rows reading `last quote 1%`, and `No Touchdown ·
    # last quote 4%` under a touchdown that had demonstrably happened. Band 1 could
    # not see any of it: `is_winner IS TRUE` on Josh Allen (venue `close_time`
    # 00:27:51Z) excluded a market whose other legs closed at 01:22:03Z.
    # Inside the 3-day window that day: 427 tickers eligible, and **559 more,
    # carrying 14,405 ungraded legs, excluded by that clause alone** — the
    # locked-out cohort larger than the admitted one.
    #
    # This is the MIRROR of #5146 in the same clause: that fixed "one untouched leg
    # hides the market", this fixes "one graded winner hides the market". Same false
    # equivalence between a market and its legs, opposite direction. The EXISTS
    # clause below already asks the right question, so the fix is a DELETION.
    #
    # BAND 3 NEEDS NO EDIT, and that is worth stating because it is the one place
    # a reader will expect one. `_select_kalshi_early_settled_tickers` excludes
    # what band 1 will take by carrying band 1's membership inverted — `NOT
    # (status = 'resolved' AND EXISTS (…))`. That was an OVER-estimate of band 1
    # while this clause stood (band 1 also required no winner); band 3's own
    # `NOT EXISTS (is_winner IS TRUE)` meant the difference was empty, so nothing
    # was ever lost. After the deletion the two are EXACT complements and the
    # comment there becomes literally true. The bands stay disjoint either way.
    #
    # SAFE, and the load-bearing reason is not any of the three below — it is that
    # THIS DELETION WIDENS NO POPULATION. Band 2's `EXISTS` is this band's own with
    # the `ungradeable_result` limb removed, i.e. strictly WIDER, and band 2 has
    # never carried a winner clause. So every ticker the deletion newly admits was
    # already reachable by band 2 and already flows through the identical writer
    # below; what changes is WHEN it is asked about, never WHETHER. A defect this
    # could introduce would have to be a defect band 2 already has.
    #
    # The three local reasons, which is why band 2 is safe too: the grade is keyed
    # on the venue's own per-ticker `result` and is idempotent, `api_settlement` is
    # the top authority rung so no downgrade is reachable, and the
    # `clean_resolution` price fallback fires only `if not nested` — when the venue
    # returns NO markets — behind a `HAVING` that refuses any market holding a
    # winner outside `OVERWRITABLE_WINNER_SOURCES` (`api_settlement` is not in it).
    #
    # #5146 — WHY THE TEST WAS `IS TRUE` AND NOT `IS NOT NULL`, kept because it is
    # why the deleted clause could not simply be widened. It shipped as
    # `NOT EXISTS (… fo.is_winner IS NOT NULL)`, reading "no grade on any leg".
    # It does not mean that. `futures_outcomes.is_winner` is
    # `nullable=True, default=False, server_default=text("false")`
    # (`app/models/models.py`), so a leg NO grader has ever touched stores FALSE —
    # NULL is the rare shape, produced mainly by #1852's retraction. The old clause
    # therefore read the column's own DEFAULT as a grade, and one untouched leg
    # was enough to hide the whole market from this band.
    #
    # MEASURED on production 2026-09-11 07:30–07:55Z, running this statement with
    # `AUTHORITATIVE_SOURCES_SQL` imported rather than retyped: the old clause made
    # 2,416 tickers eligible inside the 3-day window, this one makes 7,927 — so
    # **5,511 (70%) of freshly-settled tickers could never enter the fast lane** and
    # fell to band 2's ~11-day alphabetical wrap. Venue-confirmed at the time:
    # `KXNFLPASSTDS-26SEP10SFLAR` (last night's SF–LAR game) was 9/9 `finalized`
    # with three `yes` results while every stored leg — Purdy 1+ through
    # Stafford 5+ — sat at `is_winner=false, resolution_source=NULL`, i.e. the page
    # said Brock Purdy threw no touchdown passes.
    #
    # It is BUDGET-NEUTRAL: the band still takes at most `fresh_limit` tickers per
    # cycle, so only WHICH tickers are asked about changes — no extra venue calls
    # on a phase that already dies on its budget (#4740). And it self-drains: the
    # venue's answer lands as `api_settlement` (tier 3, an upgrade over the
    # `all_losers` tier-1 heuristic that dominates this cohort), after which the
    # authority clause below excludes the market.
    #
    # #1121 — MEMBERSHIP AND ORDERING ARE DIFFERENT QUESTIONS, SO THEY ARE
    # DIFFERENT EXPRESSIONS. The window above asks "could this be recent?" and
    # must stay `COALESCE`: the constant block's 79% measurement is exactly why,
    # and narrowing it would lose four settlements in five. The ORDER BY asks a
    # second question the COALESCE answers wrongly — "of the members, which did
    # the VENUE settle most recently?" — because `settled_at` is OUR OBSERVATION
    # STAMP. A catch-up sweep that finally reaches a five-week-old market writes
    # `settled_at = now` and thereby promotes that market to the head of a band
    # whose entire purpose is what a reader is looking at RIGHT NOW.
    #
    # MEASURED on production 2026-09-14 09:25Z, running both orderings over the
    # identical membership set (3,945 tickers, all with both columns set):
    #
    #   * under `COALESCE`, **214 of the 400 fast-lane slots (53.5%) went to
    #     markets the venue settled more than SEVEN DAYS ago**, and **699 tickers
    #     settled inside the last 24 h were evicted below the cutoff**;
    #   * under `LEAST`, 400/400 slots go to markets settled inside 24 h and 0 go
    #     to anything older than seven days.
    #
    # Venue-confirmed at the time: Sunday night's Cowboys–Giants (`…-26SEP13DALNYG`)
    # had seven player-prop event tickers — Receiving Yards, Receptions, Rushing
    # Yards, Touchdowns, Passing Yards, Fantasy Points, Team Sacks, 334 legs — that
    # Kalshi had FINALIZED with real yes/no results (read live off
    # `/markets?event_ticker=…`: 101/101, 82/82, 48/54 declared) while every stored
    # leg sat at `resolution_source = NULL`. They ranked **1161–1172** under
    # `COALESCE`, i.e. ~770 places past the cutoff, behind Korean-baseball games
    # from 9 August whose `settled_at` had been stamped that morning. Under `LEAST`
    # the same tickers rank 36–120. The reader-visible cost was the most-read
    # settled page in the product printing "Resolved · grading unavailable" over
    # 85 of 85 props eight hours after the whistle.
    #
    # `LEAST` and not another COALESCE because Postgres `LEAST` IGNORES NULLs
    # (unlike most dialects): a row with only one of the two columns keeps exactly
    # its old key, so the 51 future-dated rows (#2644's field mechanism, where
    # `resolution_date > settled_at`) correctly order on `settled_at` and the
    # pre-`settled_at` cohort correctly orders on `resolution_date`. The key moves
    # only where BOTH are set AND the venue's own date is the earlier one — 3,894
    # of 3,945 today. Rows that sink are not stranded: they fall to band 2, which
    # is where they lived before this band existed.
    fresh_tickers: list[str] = []
    if fresh_limit > 0:
        not_resting = (
            """
                  AND NOT EXISTS (
                      SELECT 1 FROM unnest(CAST(:resting AS text[])) AS r(ticker)
                      WHERE r.ticker = fm.external_id
                  )"""
            if resting
            else ""
        )
        fresh_rows = await session.execute(
            text("""
                SELECT fm.external_id
                FROM futures_markets fm
                WHERE fm.source = 'kalshi'
                  AND fm.status = 'resolved'
                  AND COALESCE(fm.settled_at, fm.resolution_date)
                      >= NOW() - make_interval(days => :floor_days)
                  AND COALESCE(fm.settled_at, fm.resolution_date) <= NOW()
                  AND EXISTS (
                      SELECT 1 FROM futures_outcomes fo
                      WHERE fo.market_id = fm.id
                        AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                        AND COALESCE(fo.resolution_source, '') <> 'ungradeable_result'
                  )""" + not_resting + """
                GROUP BY fm.external_id
                ORDER BY MAX(LEAST(fm.settled_at, fm.resolution_date)) DESC
                LIMIT :fresh_limit
            """),
            {
                "fresh_limit": fresh_limit,
                "floor_days": _FRESH_SETTLEMENT_FLOOR_DAYS,
                **({"resting": list(resting)} if resting else {}),
            },
        )
        fresh_tickers = [r[0] for r in fresh_rows.all()]

    # BAND 2 — the alphabetical tail, unchanged in shape and with its OWN budget.
    # It keeps the whole 71k-ticker population moving; the recency band only ever
    # jumps the queue for what a reader is looking at right now.
    if not include_tail:
        return fresh_tickers, []

    tail_rows = await session.execute(
        text("""
            SELECT fm.external_id
            FROM futures_markets fm
            WHERE fm.source = 'kalshi'
              AND fm.status = 'resolved'
              AND fm.external_id > :cursor
              AND EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
              )
            GROUP BY fm.external_id
            ORDER BY fm.external_id ASC
            LIMIT :limit
        """),
        {"limit": tail_limit, "cursor": cursor},
    )
    return fresh_tickers, [r[0] for r in tail_rows.all()]


async def _select_kalshi_early_settled_tickers(session, limit: int) -> list[str]:
    """Pick tickers the VENUE has settled that NO OTHER BAND WILL EVER ASK ABOUT.

    #6012. A THIRD band, deliberately a separate function with a separate budget
    rather than a third return value from `_select_kalshi_settlement_tickers`:
    that function's two bands are pinned to sum to exactly `limit`
    (`_fresh_settlement_budget`), and this band must not take a ticker from
    either of them (gotcha #34).

    The population is defined by a contradiction inside our OWN rows, so it needs
    no venue read to find and no ground truth to justify:

      * at least one leg carries a TIER-3 settlement, i.e. the venue has
        demonstrably already settled part of this market; and
      * NO leg is a winner, so we hold no answer for it; and
      * NO leg is one the recency band could qualify on — every leg is either
        authoritative or `ungradeable_result` — so that band's own `EXISTS`
        clause excludes this market and nobody else is coming.

    That third bullet used to read "our market row nevertheless says it is not
    resolved", and the constant block above records what that cost: a status
    write from an unrelated sweep took both founding specimens out of the band
    five hours after it shipped. Status is a thing that changes under us;
    "which band can see these legs" is a property of the legs, and the recency
    band's clause is the one place to read it from. Complementary by
    construction, so the trapdoor cannot reopen.

    A market whose legs the venue is settling is a market the venue has decided
    or is deciding. Asking costs one `GET /events/{ticker}`; the grader then
    writes only what the venue actually says.

    `AUTHORITATIVE_SOURCES_SQL` is imported rather than retyped so this band can
    never drift from the tier-3 set the two bands above test against — and the
    exclusion clause below is the recency band's own `EXISTS` inverted, for the
    same reason.
    """
    if limit <= 0:
        return []
    # Keep the two predicates as market-id index probes. A semi-join on the
    # authority predicate can scan all 11.2 million outcomes before checking
    # the market's date. OFFSET 0 keeps the probes correlated without changing
    # which rows qualify.
    rows = await session.execute(
        text("""
            SELECT fm.external_id
            FROM futures_markets fm
            WHERE fm.source = 'kalshi'
              AND fm.resolution_date IS NOT NULL
              AND fm.resolution_date <= NOW() + make_interval(days => :future_days)
              AND fm.resolution_date >= NOW() - make_interval(days => :floor_days)
              AND NOT EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND fo.is_winner IS TRUE
                  OFFSET 0
              )
              AND EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND COALESCE(fo.resolution_source, '') IN """ + AUTHORITATIVE_SOURCES_SQL + """
                  OFFSET 0
              )
              -- "Will band 1 actually take this ticker?" — BOTH of its gates,
              -- not just the leg one. Band 1 needs `status = 'resolved'` AND a
              -- leg that is neither authoritative nor `ungradeable_result`. A
              -- market failing EITHER is one nobody else asks about, and is
              -- this band's whole reason to exist.
              --
              -- Writing only the leg half here is the bug this clause replaced,
              -- wearing different clothes: it would have dropped every OPEN
              -- market carrying an ordinary ungraded leg — visible to band 1 by
              -- legs but not by status — straight back into the same gap.
              AND NOT (
                  fm.status = 'resolved'
                  AND EXISTS (
                      SELECT 1 FROM futures_outcomes fo
                      WHERE fo.market_id = fm.id
                        AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                        AND COALESCE(fo.resolution_source, '') <> 'ungradeable_result'
                  )
              )
            GROUP BY fm.external_id
            ORDER BY MIN(fm.resolution_date) ASC
            LIMIT :limit
        """),
        {
            "limit": limit,
            "floor_days": _FRESH_SETTLEMENT_FLOOR_DAYS,
            "future_days": _EARLY_SETTLED_FUTURE_DAYS,
        },
    )
    return [r[0] for r in rows.all()]


async def _select_kalshi_early_settled_longdated_tickers(
    session, limit: int, cursor: str
) -> list[str]:
    """Band 4 — the venue settled it YEARS before its own end date.

    #7857. Band 3 answers "the venue settled this at about the time it said it
    would"; its `resolution_date <= NOW() + _EARLY_SETTLED_FUTURE_DAYS` ceiling is
    a recency proxy, and an early settlement is precisely the event that makes the
    stored end date the wrong clock to read. This band is band 3's population with
    that ceiling INVERTED, so the two are disjoint by construction and neither can
    take a ticker from the other (gotcha #34).

    The rest of the membership test is band 3's, unchanged and for its reasons:
    a TIER-3 leg proves the venue has already settled part of this market, no
    winner proves we hold no answer, and the inverted band-1 clause proves nobody
    else is coming. `AUTHORITATIVE_SOURCES_SQL` is imported rather than retyped so
    this band can never drift from the tier-3 set the three bands above test
    against.

    THE SPECIMEN (production 2026-09-21, venue read per notice 26/27). Market
    112815 "Next Fed rate hike?", `external_id` `FEDHIKE`, served at
    `/futures/112815` as a **95% hero with a live chart over an answered
    question**. Kalshi finalized its three top rungs `result='yes'` at
    2026-09-16T19:08:29Z; we store all six legs `is_winner=false`. Running the
    SHIPPED band-3 clause against that row, every gate passes except the ceiling,
    which it misses by 466 days (`resolution_date` 2028-01-01).

    WHY NOTHING ELSE WAS EVER GOING TO ASK, and why the fix is here rather than in
    the poller. The venue RETIRED the `FEDHIKE` series into successor `KXFEDHIKE`
    (read live: `/markets?series_ticker=FEDHIKE` returns 0 in every status, while
    `/markets?series_ticker=KXFEDHIKE` returns the three finalized rungs, their
    market and event tickers UNCHANGED). Discovery and polling are keyed on the
    SERIES, so they went dark and `futures_markets.status` never became
    `'resolved'` — which is what blinds bands 1 and 2 (gotcha #33, one step on).
    But this band's grader knocks on `GET /events/{ticker}`, and the EVENT ticker
    is what we store: `/events/FEDHIKE` still answers **200** with the three
    finalized markets. The door we need was never shut; only the band that uses
    it could not see the row.

    ORDERED BY CURSOR, NOT BY DATE, AND THAT IS THE LOAD-BEARING CHOICE. A market
    leaves this population only when a leg is graded a WINNER. A ladder the venue
    has settled only NOes on — deciding rung years out — therefore stays for ever,
    and under `ORDER BY resolution_date ASC LIMIT n` it would sit at the head of
    every cycle and starve everything behind it. Band 2 solved this exact shape
    for the 71k-ticker tail with an alphabetical cursor; this is that pattern,
    on its own Redis key.
    """
    if limit <= 0:
        return []
    rows = await session.execute(
        text("""
            SELECT fm.external_id
            FROM futures_markets fm
            WHERE fm.source = 'kalshi'
              AND fm.resolution_date IS NOT NULL
              AND fm.resolution_date > NOW() + make_interval(days => :future_days)
              AND fm.external_id > :cursor
              AND NOT EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND fo.is_winner IS TRUE
              )
              AND EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND COALESCE(fo.resolution_source, '') IN """ + AUTHORITATIVE_SOURCES_SQL + """
              )
              -- Band 1's two gates, inverted, exactly as band 3 carries them: a
              -- market it would take is not this band's business.
              AND NOT (
                  fm.status = 'resolved'
                  AND EXISTS (
                      SELECT 1 FROM futures_outcomes fo
                      WHERE fo.market_id = fm.id
                        AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                        AND COALESCE(fo.resolution_source, '') <> 'ungradeable_result'
                  )
              )
            GROUP BY fm.external_id
            ORDER BY fm.external_id ASC
            LIMIT :limit
        """),
        {
            "limit": limit,
            "cursor": cursor,
            "future_days": _EARLY_SETTLED_FUTURE_DAYS,
        },
    )
    return [r[0] for r in rows.all()]


async def _select_kalshi_status_sync_tickers(
    session, limit: int, cursor: str
) -> list[str]:
    """Band 5 — WE HOLD THE VENUE'S ANSWER AND OUR STATUS STILL SAYS OTHERWISE.

    #7870. Bands 1-4 all decide membership on whether a market needs GRADING.
    This one exists because grading and status are two different claims, and
    #7857 is the case where the first landed and the second did not: the legs
    carry the venue's verdict, `futures_markets.status` still reads `open`, and
    the frontend gates every settled affordance on that column (`gradedWinner()`
    returns null unless `status === "resolved"`). So the page reads LIVE over a
    question we have already answered, and no band is coming.

    WHY NO BAND IS COMING — this is the whole argument, and each half is one
    clause of one other band:

      * bands 1 and 2 require `fm.status = 'resolved'`, which is the very thing
        that is wrong with these rows. Asking them to fix it is circular.
      * bands 3 and 4 require `NOT EXISTS (fo.is_winner IS TRUE)` — correctly,
        since their job is to fetch an answer we lack. The instant one of them
        succeeds, the market it just graded leaves their population for ever.

    So this band is the EXACT COMPLEMENT of both pairs, on one clause each, and
    is therefore disjoint from all four by construction (gotcha #34): `status <>
    'resolved'` against bands 1/2, `EXISTS (an authoritative winner)` against
    bands 3/4. It takes no ticker any other band would have taken, and it has
    its own budget and its own cursor so it cannot spend theirs.

    THE SPECIMEN, AND WHY THE FIRST ATTEMPT AT #7870 COULD NOT REACH IT.
    Market 112815 `FEDHIKE` "Next Fed rate hike?" is served at `/futures/112815`
    as a 95% hero with a live chart over a question Kalshi finalized on
    2026-09-16. #7857's band 4 graded its three rungs — and in doing so moved it
    out of band 4. By the time the status write shipped, production read
    `status='open'`, 6 legs, 3 winners, all `api_settlement`, and NO SELECTOR IN
    THE PRODUCT COULD NAME IT. The status write was correct and unreachable; a
    test that stubs the selectors and force-feeds the ticker cannot see that,
    which is exactly what CERT-3263 blocked the first presentation for.

    MEASURED BEFORE BUILDING, at the venue (notice 26/27), 2026-09-21 — a
    CENSUS of the band's whole population, not a sample, because "flip status in
    bulk" is a serve-time change and `status` filters feed, search and the
    category pages. All **736** members probed on
    `GET /events/{ticker}?with_nested_markets=true`, zero errors:

      * **13 all-terminal** → the band asks, the venue confirms, the row flips.
        `FEDHIKE` is one of them, and so are four finished WNBA season win
        totals (`KXWNBAWINS-26{GS,MIN,NY,TOR}`), the Rays' (`KXMLBWINS-TB-26`),
        Hurricane Karina's category, two Drake YouTube-views markets and the
        `KXJUSTICEDEMWIN-26NOV03` / `KXDSAWINS-26NOV03` pair — every one of them
        a page reading live over a settled question right now.
      * **298 mixed** → correctly HELD. This is the population's dominant shape
        and the reason the band is safe: a settled rung on a live ladder
        (`KXNFLWINSWEEK-26W8`, 62 finalized + 180 active) is an ordinary,
        correct `open` market and `all_terminal` refuses it.
      * **425 empty** → correctly HELD. The venue answers 200 with no markets
        and `all_terminal([])` is False on purpose: an absence is not a
        settlement (gotcha #53).

    A gate that fires on 13 of 736 and holds 723 is discriminating, which is the
    property worth having; the 13 is the smaller half of the claim.

    WHY THE OBVIOUS NARROWER POPULATION IS WORSE, banked so nobody re-derives
    it: "every leg authoritatively graded" sounds tighter and is not — it is
    1,160 rows of which ZERO of 69 probed were terminal at the venue, because
    `api_settlement` legs are written by the CAL-P1004 fabricator shape on
    markets the venue still calls `active` (`KXMIDTERMMOV-FLSEND`). One
    authoritative WINNER is the signal; a count of graded legs is not.

    ORDERED BY CURSOR, NOT BY DATE, AND HERE THE REASON IS STRONGER THAN BAND
    4's. A member leaves this population only when its status flips, and the
    census says 723 of 736 will never flip — the venue has not finished them. A
    date sort would therefore re-probe the same permanent head every cycle, for
    ever, and the 13 rows that need the work would be reached only if they
    happened to sort early. Band 2 solved this shape for the 71k-ticker tail
    with an alphabetical cursor; this is that pattern, on its own Redis key.

    `AUTHORITATIVE_SOURCES_SQL` is imported rather than retyped so this band can
    never drift from the tier-3 set the four bands above test against.

    This band SELECTS; it does not write. The status write stays where it is, at
    the end of the per-ticker loop, behind `kms.all_terminal(...)` on the
    venue's own nested statuses — so the venue remains the only thing that can
    settle a market, and this band only decides who gets asked.
    """
    if limit <= 0:
        return []
    rows = await session.execute(
        text("""
            SELECT fm.external_id
            FROM futures_markets fm
            WHERE fm.source = 'kalshi'
              AND fm.status <> 'resolved'
              AND fm.external_id > :cursor
              AND EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND fo.is_winner IS TRUE
                    AND COALESCE(fo.resolution_source, '') IN """ + AUTHORITATIVE_SOURCES_SQL + """
              )
            GROUP BY fm.external_id
            ORDER BY fm.external_id ASC
            LIMIT :limit
        """),
        {"limit": limit, "cursor": cursor},
    )
    return [r[0] for r in rows.all()]


async def _select_kalshi_retracted_open_tickers(
    session, limit: int, cursor: str
) -> list[str]:
    """Band 6 — every leg is a retraction or never graded, and our status still says open.

    #7000. A market whose every leg carries `ungradeable_result` is refused by
    each of the five bands above on one clause apiece:

      * band 1 skips retracted legs by name ("a decision, not a gap");
      * band 2 requires `status = 'resolved'`;
      * bands 3 and 4 require at least one AUTHORITATIVE leg;
      * band 5 requires an authoritative WINNER.

    `kalshi_resolution_sweep` ranks this same cohort second (#7000's
    `RETRACTED_COHORT_RANK_SQL`), but only among rows its own predicate admits,
    and that predicate drops every row whose `resolution_date` is earlier than
    its `expiration_time` — the sweep reads those as already answered. So until
    the stored date passes and the #1818 date flip hands the row to band 2, the
    venue's answer is never fetched.

    THE SPECIMEN (production 2026-09-30, venue read per notice 26/27). The MLB
    regular season ended 2026-09-27. Kalshi finalized `KXMLBBESTRECORD-26`,
    `KXMLBWORSTRECORD-26` and the five `KXLEADERMLB*` stat races by 01:42Z on
    the 28th, each with exactly one `yes`. We held all seven at `status='open'`,
    `resolution_date` 2026-10-15 < `expiration_time` 10-22/10-29, every leg
    `is_winner=false / ungradeable_result` — Milwaukee, which had the best
    record, included — and the Yankees' team page offered "Worst Record 1%" and
    "Lowest ERA 1%" as open questions two days later. 2,089 open retracted rows
    sat outside the sweep's predicate that morning, so no rail could reach them.

    Membership proves nothing about settlement. `repair_kalshi_fabricated_loss`
    writes the retraction over an `api_settlement` stamp, and CAL-P1004 measured
    that most such stamps were written on markets still trading. #7000's venue
    probe of this cohort found ~12% finalized. That is why this is a cursor
    with a fixed budget and not a sort: most members are re-asked and correctly
    left alone, and a date sort would re-probe the same permanent head forever.

    NEVER-GRADED LEGS RIDE ALONG (stage A of the after-check, 2026-09-30 23:35Z).
    Band 6 reached `KXLEADERMLB*` and graded 5 of 13 boards. The other 8 were
    finalized at Kalshi but each carried 1-6 legs with `resolution_source IS
    NULL` beside 27-72 retractions (a leg listed after the retraction pass), so
    "every leg is a retraction" kept the whole board out. The Cubs' page still
    served "WAR Leader 99.5%" for a race that had ended on 09-28. So the cohort is: at
    least one retraction, and no leg carrying any OTHER stamp. A NULL leg asks
    nothing new of the grader (bands 1-4 feed it NULL legs every cycle), and an
    all-NULL board with no retraction stays out: nothing was ever read for it.
    Measured the same evening: 3,740 members before, +455 with this rule.

    Disjoint from bands 1-5 by construction (gotcha #34): a member has no
    authoritative leg for bands 3-5, `status <> 'resolved'` keeps it off band 2,
    and band 1 requires `status = 'resolved'` too. The grader writes the
    venue's `api_settlement` over the retraction (tier 3 over tier 1, an
    upgrade) only where the venue declared a side, and the #7870 status flip in
    the same pass closes the board only when every nested market is terminal.
    This band SELECTS; it writes nothing.
    """
    if limit <= 0:
        return []
    rows = await session.execute(
        text("""
            SELECT fm.external_id
            FROM futures_markets fm
            WHERE fm.source = 'kalshi'
              AND fm.status <> 'resolved'
              AND fm.external_id > :cursor
              AND EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND fo.resolution_source = :retraction
              )
              AND NOT EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND fo.resolution_source IS NOT NULL
                    AND fo.resolution_source <> :retraction
              )
            GROUP BY fm.external_id
            ORDER BY fm.external_id ASC
            LIMIT :limit
        """),
        {"limit": limit, "cursor": cursor, "retraction": RETRACTION_SOURCE},
    )
    return [r[0] for r in rows.all()]

#: Band 7's cold cursor: any instant before the window's floor. A real datetime,
#: not a SQL literal, because asyncpg binds `CAST(:x AS timestamptz)` as a typed
#: parameter and refuses a string.
_EXPIRING_UNGRADED_COLD_AGE = datetime(1970, 1, 1, tzinfo=timezone.utc)


async def _select_kalshi_expiring_ungraded_tickers(
    session, limit: int, cursor: tuple[datetime, str] | None
) -> list[tuple[str, datetime]]:
    """Band 7 (#1853) — never-graded markets inside the retrievable window, oldest first.

    Returns `(event ticker, venue age key)` pairs in walk order; the caller stores
    the LAST pair as the cursor. See the constant block above
    `_EXPIRING_UNGRADED_MAX_TICKERS` for why each clause is here.

    Membership is per ROW and the age key is the group's MIN, so a ticker
    stored on several rows sorts by its oldest in-window row. The keyset compares
    `(age, ticker)` as a row value, so two tickers sharing an age cannot be
    skipped or repeated across a cursor boundary.
    """
    if limit <= 0:
        return []
    cursor_age, cursor_ticker = cursor or (_EXPIRING_UNGRADED_COLD_AGE, "")
    rows = await session.execute(
        text("""
            SELECT fm.external_id,
                   MIN(LEAST(fm.settled_at, fm.resolution_date)) AS venue_age
            FROM futures_markets fm
            WHERE fm.source = 'kalshi'
              AND fm.status = 'resolved'
              AND LEAST(fm.settled_at, fm.resolution_date)
                  < NOW() - make_interval(days => :floor_days)
              AND LEAST(fm.settled_at, fm.resolution_date)
                  >= NOW() - make_interval(days => :purge_days)
              AND EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id
                    AND fo.resolution_source IS NULL
              )
            GROUP BY fm.external_id
            HAVING (MIN(LEAST(fm.settled_at, fm.resolution_date)), fm.external_id)
                   > (CAST(:cursor_age AS timestamptz), CAST(:cursor_ticker AS text))
            ORDER BY venue_age ASC, fm.external_id ASC
            LIMIT :limit
        """),
        {
            "limit": limit,
            "floor_days": _EXPIRING_UNGRADED_FLOOR_DAYS,
            "purge_days": _EXPIRING_UNGRADED_PURGE_DAYS,
            "cursor_age": cursor_age,
            "cursor_ticker": cursor_ticker,
        },
    )
    return [(r[0], r[1]) for r in rows.all()]


#: Phase 0c-repair's promotion, hoisted to module level so a test can execute
#: THE SHIPPED STATEMENT (#4745, CAL-P1086).
#:
#: The claim "#4745's repair is not re-promoted six hours later" is a claim
#: about what this SQL does to a row the repair just nulled, and a test that
#: retyped the statement would be asserting agreement with its own copy. Phase
#: 0c is 24 lines inside a 700-line task function, so the only way to run the
#: real one is to name it. `test_phase_0c_does_not_re_promote_a_withdrawn_row`
#: imports THIS constant and runs it against a real Postgres.
#:
#: The `NOT lone_ask_on_empty_book_sql(...)` clause is the guard shipped in
#: `ece46743`: a lone ask on an empty Kalshi book is an offer nobody took, not a
#: price, and the row is skipped rather than the outcome — so a leg that opened
#: on an empty book and later traded still gets its opening from the first
#: snapshot that WAS a real price.
#:
#: The `NOT empty_polymarket_book_sql(...)` clause is the same rule for the
#: other venue (#9083). The Kalshi guard is Kalshi-scoped on purpose
#: (CERT-2508), so a Polymarket book with no bid and the ask at $1.00, priced
#: from one 1c trade, sailed through and printed "Turner's 1+ hits + runs +
#: rbis was marked 1% — and it hit". Each venue's rule carries its own
#: bookmaker term, so the two can sit side by side without either governing
#: the other's rows.
#:
#: The `fos.captured_at <= fm.resolution_date` clause is #7648, and it is the
#: write-side half of the same rule #7642 gave the Polymarket poll: "the
#: earliest snapshot we hold" and "a price taken before the answer was known"
#: are different claims, and for a market first seen after it settled they come
#: apart completely — #2027 measured only 481 of 35,976 hindsight rows (1.34%)
#: holding ANY snapshot before their own `resolution_date`, and 0 of 1,259 for
#: `hockey/container_member`. `resolution_date` is when trading stops
#: (CAL-P989/#2660), so a snapshot at or before it is a price somebody could
#: still have taken. The bound is `<=` because the read side classifies
#: `opening_captured_at > fm.resolution_date` as `after_resolution`
#: (`app/utils/calibration_price_provenance.py`); this clause accepts exactly
#: that predicate's complement, so what the writer banks and what the reader
#: would exclude can never disagree.
#:
#: It is strictly conservative: it can only promote FEWER openings, never a
#: different one, and it rewrites no stored value. Where no honest snapshot
#: exists the `CROSS JOIN LATERAL` drops the outcome and the opening stays NULL,
#: which is the true answer — we never saw a price for it.
#:
#: `opening_captured_at` is written from the SAME snapshot the price comes from,
#: for the same reason: a promoted price whose stamp stays NULL lands in the
#: `no_capture_ts` provenance class rather than a dated one, and a row we DO
#: know the time of must not sit in the bucket that means "we do not know when
#: we first looked" (gotcha #53). The stamp and the price are one fact and are
#: written together — a stamp describing some earlier, withdrawn opening would
#: be worse than none.
#:
#: #7665 — TWO CONSTANTS, ONE TEXT. This promotion now has two callers: the
#: in-pipeline phase below (which the task's own budget gates have never let
#: run — that IS #7665) and the dedicated beat that exists because of it. They
#: are both `.format()`ed from the single template here, so the only thing that
#: can differ between them is the id bound, and
#: `test_the_two_phase_0c_constants_differ_only_by_the_id_bound` reconstructs
#: one from the other to prove it. A second hand-typed statement for the beat
#: would have re-opened the exact hole CAL-P1086 hoisted this constant to close:
#: the integration gate would be executing the one nothing runs.
_PHASE_0C_REPAIR_TEMPLATE = f"""
    WITH first_snaps AS (
        SELECT fo2.id AS outcome_id, snap.probability, snap.captured_at
        FROM futures_outcomes fo2
        JOIN futures_markets fm ON fm.id = fo2.market_id
        CROSS JOIN LATERAL (
            SELECT fos.probability, fos.captured_at
            FROM futures_odds_snapshots fos
            WHERE fos.outcome_id = fo2.id
              AND fos.probability > 0 AND fos.probability < 1
              AND NOT {lone_ask_on_empty_book_sql("fos")}
              AND NOT {empty_polymarket_book_sql("fos")}
              AND (fm.resolution_date IS NULL
                   OR fos.captured_at <= fm.resolution_date)
            ORDER BY fos.captured_at ASC
            LIMIT 1
        ) snap
        WHERE fm.status = 'resolved'
          AND fo2.opening_probability IS NULL{{id_bound}}
        LIMIT 100000
    )
    UPDATE futures_outcomes fo
    SET opening_probability = fs.probability,
        opening_source = 'first_snapshot',
        opening_captured_at = fs.captured_at
    FROM first_snaps fs
    WHERE fo.id = fs.outcome_id
"""

#: The unbounded promotion, exactly as it has shipped. It takes NO bind
#: parameters, so the bare paramless execute stays the call that the pipeline
#: phase and the CAL-P1086 / #7648 integration gates all make. (The literal call
#: is deliberately not spelled out in this comment: two guards anchor on it as a
#: source substring, and a comment that repeats it satisfies them without any
#: code doing so.)
PHASE_0C_REPAIR_SQL = _PHASE_0C_REPAIR_TEMPLATE.format(id_bound="")

#: The same promotion restricted to an explicit slice of outcome ids, for the
#: keyset-cursor beat. The bound is an id ARRAY rather than a `BETWEEN` range
#: because the beat already holds the ids it selected: re-deriving the window
#: inside the UPDATE would let the two disagree about which rows the cursor was
#: advanced over, and the cursor is advanced over what was EXAMINED.
PHASE_0C_REPAIR_SQL_BOUNDED = _PHASE_0C_REPAIR_TEMPLATE.format(
    id_bound="\n          AND fo2.id = ANY(:outcome_ids)"
)

#: Phase 0c-repair's own beat (#7665). Sized so the run is bounded by what it
#: EXAMINES, not by what it finds: `_PHASE_0C_SCAN` ids per batch, an absolute
#: wall under the task's soft limit, and a Redis keyset cursor that wraps.
_PHASE_0C_CURSOR_KEY = "bainluck:phase_0c_repair_cursor"
_PHASE_0C_CURSOR_TTL_S = 86400 * 14
_PHASE_0C_SCAN = 50000
_PHASE_0C_MAX_RUNTIME = 480.0


async def _repair_openings_from_first_snapshot(
    *, scan: int = _PHASE_0C_SCAN, deadline: float | None = None
):
    """Phase 0c-repair as a dedicated, bounded, resumable beat (#7665).

    WHY THIS IS NOT A PHASE. `PHASE_0C_REPAIR_SQL` has one in-pipeline call
    site, `retro_repair_tagging`, and it sits below five `_cannot_afford` gates
    on a pipeline whose own source says the budget exit "is not the rare path,
    it is the ONLY path" (#4658). So #7648's clause — merged, released, live in
    the slug — promotes nothing, and neither does anything else this phase
    would repair. This is the remedy this repo has already used four times for
    exactly this cause: `calibration_prices` (#180), `poly_under_signflip`
    (#145), `impossible_both_sides_null` (#146) and `both_winner_guess_flip`
    (#997) were all starved phases and are all standalone healthy beats today.

    WHY A CURSOR AND NOT PLAIN MONOTONICITY. `compute_calibration_prices`, the
    closest of those precedents, needs no cursor: every row it selects gets
    priced, so the population shrinks and "resume from the remaining NULL rows"
    reaches the tail. This population does NOT shrink. A resolved outcome with
    no honest snapshot at or before its `resolution_date` is unrepairable and
    stays `opening_probability IS NULL` forever — the `CROSS JOIN LATERAL`
    drops it, which is the true answer (we never saw a price for it). Selecting
    "the first 100,000 repairable rows" from the head therefore re-grinds the
    same dead prefix every run and never reaches the far end of the table:
    gotcha #34's starved tail, arriving through a filter instead of a counter.
    So the cursor advances over what was EXAMINED, not over what was repaired.

    WHY IT MUST STILL WRAP. Advancing past an unrepairable row would be a
    permanent skip if the row could never become repairable — but it can.
    `backfill_polymarket_history` and `kalshi_cliff_drain` both insert snapshots
    dated BEFORE the row's `resolution_date` long after it resolved, and such a
    row becomes promotable the moment they do. So exhausting the table deletes
    the cursor and the next run restarts from the head, as
    `_recover_datagolf_participation` and the Kalshi ticker walks do.

    WHY THE SLICE IS SELECTED SEPARATELY. The shipped statement's `LIMIT` bounds
    its OUTPUT: the lateral is an inner join, so unrepairable rows are filtered
    before the limit counts them and the walk runs as deep as it must to find
    100,000 promotions. Reading the ids first makes the batch bounded by rows
    EXAMINED, which is the quantity that has to be bounded for the cost to be
    predictable, and it is the only way to know the id to advance to — the
    UPDATE can only report the rows it changed (gotcha #36: selection capacity
    is not completed work, and here its converse, work is not what was changed).

    AND WHY THE SLICE DOES NOT JOIN MARKET STATUS. Adding `fm.status =
    'resolved'` to the id walk would make the slice denser, and would silently
    take the bound away: the planner would walk the primary key probing
    `futures_markets` until it had collected `scan` RESOLVED rows, so an id
    range that happens to hold few of them is scanned to whatever depth it
    takes. Bounded-by-examined is the property this beat is for, so the walk
    filters on `opening_probability IS NULL` alone and lets the shipped
    statement apply the status rule. `examined` therefore counts NULL-opening
    outcomes looked at, resolved or not — it is a cost measure, not a
    population measure.

    `scan` is a task kwarg so a first production run can be made small without
    a deploy; the wall, not the batch size, is what keeps a run inside its soft
    limit.

    Returns a stats dict. `restored` is the number that means the ship is
    happening; a run reporting healthy with `restored` and `examined` both 0
    forever has recovered nothing (gotcha #53).

    AND THE DICT CARRIES A `terminal`, BECAUSE THE SENTENCE ABOVE WAS TRUE AND
    UNENFORCED (#7781). The loop below catches every exception, appends it to
    `errors` and RETURNS — so without a terminal a run that raised on its first
    batch banked `successes_24h: 1`, `consecutive_failures: 0`, `health:
    healthy`, and `verdict_for` read `not_enforced(unknown:no_terminal_fields)`.
    There was no path by which this beat could report a bad run. That matters
    more here than for most beats: the in-pipeline phase is unreachable (#7665),
    so this is the ONLY thing promoting openings, and the accuracy page prices a
    settled question with `COALESCE(calibration_probability,
    opening_probability)`.

    WHAT THE TERMINAL DELIBERATELY DOES NOT SAY. #7665 pre-registered a
    falsifier — `examined > 400,000` with `restored == 0` means the promotion is
    broken — and it was true on 2026-09-21 and it INVERTS. The cursor advances
    over what was EXAMINED, not what was repaired, and the walk wraps, so once
    the promotable population is drained the healthy steady state is exactly
    "examined a million, restored zero", forever. Encoding that falsifier here
    would turn this beat permanently red at the moment it finished its job. The
    durable form of the alarm is "restored 0 across a full WRAP cycle while
    promotable rows still exist", which needs a wrap counter this beat does not
    keep; the omission is deliberate, not an oversight.

    `deadline_hit` likewise does not downgrade: the wall stopping a run partway
    is this beat's design and was true of the healthy first fire (484.5 s,
    380,808 restored).
    """
    import time as _t

    from app.tasks.redis_state import get_redis_client
    from app.utils import busy_db_defer

    # #10090: the id walk reads ~20k blocks a call; the cursor is durable, so a
    # deferred run loses nothing and the evening runs resume where it stopped.
    if busy_db_defer.should_defer("repair_openings_from_first_snapshot"):
        return busy_db_defer.deferred_result("repair_openings_from_first_snapshot")

    stats = {
        "examined": 0,
        "restored": 0,
        "batches": 0,
        "cursor_from": None,
        "cursor_to": None,
        "wrapped": False,
        "deadline_hit": False,
        "errors": [],
    }

    _t0 = _t.monotonic()
    stop_at = _effective_stop_at(_t0, _PHASE_0C_MAX_RUNTIME, deadline)

    rc = get_redis_client()
    raw = rc.get(_PHASE_0C_CURSOR_KEY)
    raw = raw.decode() if isinstance(raw, bytes) else raw
    try:
        cursor = int(raw) if raw else 0
    except (TypeError, ValueError):
        # A malformed cursor is not a reason to grind the whole table from the
        # head silently — say so, then start from the head deliberately.
        stats["errors"].append(f"unreadable cursor {raw!r}; restarting from head")
        cursor = 0
    stats["cursor_from"] = cursor

    try:
        while True:
            if _t.monotonic() >= stop_at:
                stats["deadline_hit"] = True
                break

            async with get_task_session() as session:
                ids = [
                    r[0]
                    for r in (
                        await session.execute(
                            text(
                                """
                                SELECT fo.id
                                FROM futures_outcomes fo
                                WHERE fo.opening_probability IS NULL
                                  AND fo.id > :cursor
                                ORDER BY fo.id
                                LIMIT :scan
                                """
                            ),
                            {"cursor": cursor, "scan": scan},
                        )
                    ).all()
                ]

                if not ids:
                    # Walked off the end. Restart from the head next run so the
                    # rows a history backfill made promotable get another look.
                    if cursor:
                        rc.delete(_PHASE_0C_CURSOR_KEY)
                    stats["wrapped"] = True
                    break

                result = await session.execute(
                    text(PHASE_0C_REPAIR_SQL_BOUNDED), {"outcome_ids": ids}
                )
                await session.commit()
                promoted = result.rowcount or 0

            stats["restored"] += promoted
            stats["examined"] += len(ids)
            stats["batches"] += 1
            # Advance over the whole slice, repaired or not, and persist BEFORE
            # the next batch — a kill between batches must not re-grind this one.
            cursor = ids[-1]
            stats["cursor_to"] = cursor
            rc.setex(_PHASE_0C_CURSOR_KEY, _PHASE_0C_CURSOR_TTL_S, str(cursor))
    except Exception as exc:
        stats["errors"].append(str(exc))
        logger.error("Phase 0c-repair beat error: %s", exc)

    # #7781 — the terminal, graded on what the run COULD do, never on what it
    # found. `failed` only when it errored AND walked nothing, because a run
    # that examined rows did its job whatever it promoted. `no_work` when there
    # was nothing to walk: that is the wrap, and an invocation that banked
    # nothing cannot vouch for the task's health, which is exactly what
    # `_TERMINAL_NO_WORK` means. Otherwise `complete` — and a `complete` run
    # still holding `errors` is downgraded to PARTIAL by `_has_damage` with no
    # code here, which is how the malformed-cursor path stays loud: it appends
    # to `errors` before the loop, so a run that silently restarted from the
    # head reports `complete_with:errors` rather than a clean success.
    if stats["errors"] and stats["examined"] == 0:
        stats["terminal"] = "failed"
    elif stats["examined"] == 0:
        stats["terminal"] = "no_work"
    else:
        stats["terminal"] = "complete"

    logger.info(
        "Phase 0c-repair beat: examined %d in %d batches, restored %d "
        "(cursor %s→%s, wrapped=%s, deadline_hit=%s)",
        stats["examined"], stats["batches"], stats["restored"],
        stats["cursor_from"], stats["cursor_to"],
        stats["wrapped"], stats["deadline_hit"],
    )
    return stats


#: #1853: the stored legs of one Kalshi event, as the archive arm plans them.
_ARCHIVE_STORED_LEGS_SQL = """
    SELECT fo.id, fo.external_id, fo.resolution_source, fo.is_winner
    FROM futures_outcomes fo
    JOIN futures_markets fm ON fm.id = fo.market_id
    WHERE fm.source = 'kalshi' AND fm.external_id = :event_ticker
    ORDER BY fo.id
"""

async def _grade_from_archive(
    session, event_ticker: str, legs: list, stats: dict, *, dry_run: bool, expiring: bool
) -> list[int]:
    """#1853: grade one event's never-graded legs from its exact archive listing.

    The decision is :func:`app.utils.kalshi_archive_grades.plan_archive_grades`
    (shared with the attended exact-ID repair). The write is the live arm's own
    values — verdict, ``api_settlement``, settled price (#5246 / CERT-2637) — on
    ONE leg at a time, and only while that leg is still exactly as planned: no
    grade and no source. A leg graded by anyone between the read and the write
    is left alone and counted, never overwritten. Returns the ids it wrote.
    """
    from app.utils.kalshi_archive_grades import (
        ARCHIVE_GRADE_SOURCE,
        plan_archive_grades,
        stored_legs,
    )

    rows = (await session.execute(
        text(_ARCHIVE_STORED_LEGS_SQL), {"event_ticker": event_ticker}
    )).all()
    grades, refused = plan_archive_grades(legs, stored_legs(rows))
    for reason, ids in refused.items():
        if ids:
            stats["archive_refused"][reason] = stats["archive_refused"].get(reason, 0) + len(ids)
    written_ids: list[int] = []
    if dry_run:
        return written_ids
    for grade in grades:
        written = await session.execute(
            update(FuturesOutcome)
            .where(
                FuturesOutcome.id == grade.outcome_id,
                FuturesOutcome.resolution_source.is_(None),
                FuturesOutcome.is_winner.is_(None),
            )
            .values(
                is_winner=grade.is_winner,
                resolution_source=ARCHIVE_GRADE_SOURCE,
                last_updated=func.now(),
                **settled_price_values(grade.is_winner),
                price_changed_at=price_changed_at_value(
                    FuturesOutcome.current_probability,
                    FuturesOutcome.price_changed_at,
                    1.0 if grade.is_winner else 0.0,
                ),
            )
        )
        if not written.rowcount:
            stats["archive_refused"]["changed_since_read"] = (
                stats["archive_refused"].get("changed_since_read", 0) + 1
            )
            continue
        written_ids.append(grade.outcome_id)
        stats["archive_graded"] += 1
        stats["winners_set" if grade.is_winner else "losers_set"] += 1
        if expiring:
            stats["expiring_graded"] += 1
    return written_ids


class _SettlementDeadline(TimeoutError):
    """The settlement job hit its own deadline."""


@asynccontextmanager
async def _settlement_budget(deadline: float | None):
    budget = asyncio.timeout_at(deadline)
    try:
        async with budget:
            yield
    except TimeoutError:
        if not budget.expired():
            raise
        raise _SettlementDeadline from None


# Leave time to close the database and venue connections before Celery's
# 240-second soft limit. Timed-out work is retried on the next scheduled run.
_FRESH_GRADER_BUDGET_S = 210.0


async def _backfill_kalshi_winners(
    limit: int = 2000,
    dry_run: bool = False,
    *,
    fast_lane_only: bool = False,
    archive_requests: int = 0,
):
    """Fetch settled Kalshi events by ticker and set is_winner from settlement data.

    Uses targeted GET /events/{ticker} lookups instead of paginating all settled
    events. Much more efficient — O(markets needing backfill) not O(all settled).

    #4057: two bands, two budgets — everything that settled since the last cycle
    first (`_fresh_settlement_budget`), then the alphabetical cursor for the tail.

    #1121 residual — `fast_lane_only` runs bands 1 and 3 and SKIPS band 2, for the
    half-hourly `grade_fresh_kalshi_settlements` beat. See that task's docstring
    for why the cadence is the residual. Two invariants it must not break, both
    about band 2, which it is not allowed to touch at all:

    Both hang off the single `_use_tail_cursor` flag below rather than off two
    independent tests of `fast_lane_only`, because two guards for one property
    make each other unfalsifiable — see the comment at the flag.

    * it does not READ the tail cursor (it passes `""`, and the tail statement
      never runs, so the value is unused rather than merely ignored); and
    * it does not WRITE the tail cursor — INCLUDING the wrap branch. That second
      one is the trap and it is silent: `tail_tickers` is empty on every fast-lane
      run BY CONSTRUCTION, so the plain `elif _last_cursor:` arm below would
      `DELETE` the cursor every half hour and reset the 71k-ticker alphabetical
      walk to 'A' forever — gotcha #34's "one counter shared across a loop starves
      the later members", arriving through the band that was supposed to be
      untouched. An emptiness that is structural must never be read as an
      emptiness that is informative.
    """
    from app.services.kalshi_api import KalshiAPIService

    stats = {
        "tickers_queried": 0,
        "events_found": 0,
        "winners_set": 0,
        "losers_set": 0,
        "unchanged_skipped": 0,
        "not_found": 0,
        "no_result": 0,
        "api_miss": 0,
        "api_errors": 0,
        "commit_errors": 0,
        "fresh_selected": 0,
        "fresh_graded": 0,
        "fresh_unchanged": 0,
        # #4057: events left out of this run because they had nothing new lately,
        # and events this run read to no effect, which rest from now on.
        "fresh_resting": 0,
        "fresh_quiet": 0,
        # #1853 band 7 — never-graded markets nearest the purge. Its own
        # receipt for band 1's reason: the shared counters cannot say whether
        # the markets about to become unprovable were the ones graded.
        "expiring_selected": 0,
        "expiring_graded": 0,
        # #1853 archive arm — dormant unless `archive_requests` > 0. One counter
        # per archive read outcome, and the legs it graded.
        "archive_reads": {},
        "archive_graded": 0,
        "archive_refused": {},
        "tail_selected": 0,
        "early_selected": 0,
        "longdated_selected": 0,
        # #7870 band 5 — how many rows this cycle asked about BECAUSE their
        # status disagreed with their own grades. Its own counter for the same
        # reason `status_resolved` has one: a cycle that selected nothing here
        # and a cycle that selected 50 and confirmed none of them are different
        # states, and the grading counters cannot tell them apart.
        "status_sync_selected": 0,
        # #7000 band 6 — rows asked about because every leg is a retraction
        # and the status is still open. Its own counter for band 5's reason.
        "retracted_open_selected": 0,
        # #7870 — markets this pass flipped to 'resolved' because the venue
        # reported every market in the event terminal. Its OWN counter, never
        # folded into winners/losers: the grade and the status are two different
        # claims and #7857 is the case where one landed without the other.
        "status_resolved": 0,
        "errors": [],
    }

    from app.tasks.redis_state import get_redis_client

    _rc = get_redis_client()
    _cursor_key = "bainluck:kalshi_winner_backfill_cursor"
    # ONE flag, read at both ends of band 2's cursor lifecycle, so the guard is a
    # single mutable thing a test can kill. Two independent guards — "pass `''` to
    # the selector" and "skip the write" — each make the other unfalsifiable:
    # with the empty cursor in place the `elif _last_cursor:` delete is already
    # unreachable, so a test aimed at the write arm passes against a build with
    # the write arm deleted. Flip this one name and both ends move together.
    _use_tail_cursor = not fast_lane_only
    # #1853 — band 7's own flag, read at both ends of ITS cursor lifecycle (select
    # and write) for the reason above: the fast lane must neither ask band 7's
    # questions nor move band 7's key, and one name makes both falsifiable.
    _run_expiring_band = not fast_lane_only
    if _run_expiring_band:
        _expiring_cursor = _decode_expiring_cursor(
            _rc.get(_EXPIRING_UNGRADED_CURSOR_KEY)
        )
    else:
        _expiring_cursor = None
    if _use_tail_cursor:
        _raw = _rc.get(_cursor_key)
        _last_cursor = _raw.decode() if isinstance(_raw, bytes) else (_raw or "")
    else:
        _last_cursor = ""

    # #4057: only the half-hourly lane rests anything; the 6-hourly pass still
    # reads every event in the band, so nothing depends on this memory.
    resting = _load_resting_events(_rc, time.time()) if fast_lane_only else {}
    stats["fresh_resting"] = len(resting)
    quiet: dict[str, int] = {}

    deadline = (
        asyncio.get_running_loop().time() + _FRESH_GRADER_BUDGET_S
        if fast_lane_only
        else None
    )
    selection_started = monotonic()
    try:
        async with _settlement_budget(deadline), get_task_session() as session:
            fresh_tickers, tail_tickers = await _select_kalshi_settlement_tickers(
                session,
                limit,
                _last_cursor,
                include_tail=not fast_lane_only,
                **({"resting": sorted(resting)} if resting else {}),
            )
            # #1853 — band 7. Its slice comes from the SAME split the selector above
            # applied, so the tail statement's LIMIT already left room for it.
            _expiring_limit = _settlement_band_budgets(limit)[1]
            expiring_rows: list[tuple[str, datetime]] = []
            if _run_expiring_band:
                expiring_rows = await _select_kalshi_expiring_ungraded_tickers(
                    session, _expiring_limit, _expiring_cursor
                )
            # #6012 — the early-settled band. Its own budget, so it can never take a
            # ticker from the two above (gotcha #34), and it does NOT move the tail
            # cursor for the same reason the recency band does not: these tickers
            # sort anywhere in the alphabet, and letting one set the cursor would
            # skip every tail ticker between here and there.
            early_tickers = await _select_kalshi_early_settled_tickers(
                session, _EARLY_SETTLED_MAX_TICKERS
            )
            # #7857 — band 4, the long-dated half of the same question. Its own
            # budget AND its own cursor: it is disjoint from band 3 by the inverted
            # ceiling, and it must never touch band 2's key (gotcha #34). It runs in
            # the fast lane too — its cost is a fixed
            # `_EARLY_SETTLED_LONGDATED_MAX_TICKERS` lookups whatever the population
            # does, which is the whole reason it is a cursor and not a date sort.
            _longdated_cursor = _read_longdated_cursor(_rc)
            longdated_tickers = await _select_kalshi_early_settled_longdated_tickers(
                session, _EARLY_SETTLED_LONGDATED_MAX_TICKERS, _longdated_cursor
            )
            # #7870 — band 5, the rows where the GRADE landed and the STATUS did
            # not. Own budget and own cursor for gotcha #34's reason, exactly as
            # band 4 has; it is disjoint from bands 1/2 by `status <> 'resolved'`
            # and from bands 3/4 by requiring the authoritative winner they refuse,
            # so it can take a ticker from none of them. It runs in the fast lane
            # too: its cost is a fixed `_STATUS_SYNC_MAX_TICKERS` lookups whatever
            # the population does, which is what the cursor buys.
            _status_sync_cursor = _read_status_sync_cursor(_rc)
            status_sync_tickers = await _select_kalshi_status_sync_tickers(
                session, _STATUS_SYNC_MAX_TICKERS, _status_sync_cursor
            )
            # #7000 — band 6, the fully retracted markets still marked open. Own
            # budget and own cursor as bands 4 and 5 have; disjoint from all five
            # by its WHERE clause (see its docstring). Runs in the fast lane too,
            # for band 4's reason: a fixed cost whatever the population does.
            _retracted_open_cursor = _read_retracted_open_cursor(_rc)
            retracted_open_tickers = await _select_kalshi_retracted_open_tickers(
                session, _RETRACTED_OPEN_MAX_TICKERS, _retracted_open_cursor
            )
    except _SettlementDeadline:
        stats["errors"].append("selection deadline")
        stats["terminal"] = "partial"
        stats["terminal_reason"] = "selection_deadline"
        logger.warning("Kalshi winner backfill: deadline during selection")
        return stats
    selection_s = monotonic() - selection_started
    fresh_set = set(fresh_tickers)
    expiring_tickers = [t for t, _age in expiring_rows]
    expiring_set = set(expiring_tickers)

    # Band 7's cursor, on band 7 alone. A FULL batch advances it to the last
    # `(age, ticker)` returned; a SHORT one means the walk reached the young edge
    # of the window, so it wraps and the next cycle starts at the purge edge
    # again. (Band 4 wraps only on an EMPTY batch, which spends one cycle asking
    # nothing per wrap; here the batch size is a fact the caller knows.)
    #
    # Like the other cursors, it only moves after a batch finishes. An expiring
    # band also keeps its cursor before a failed venue read so that market can
    # still be asked about before the purge. An empty band wraps immediately.
    _expiring_full = bool(expiring_rows) and len(expiring_rows) >= _expiring_limit
    _expiring_written = -1
    if _run_expiring_band and not expiring_rows and _expiring_cursor is not None:
        _rc.delete(_EXPIRING_UNGRADED_CURSOR_KEY)
        logger.info(
            "Kalshi winner backfill: expiring-ungraded cursor wrapped, will restart next run"
        )

    # Each cursor advances only over that band's committed batch prefix.
    # An empty result can wrap a selected band. The fast lane never selects
    # the tail, so it must leave the tail cursor alone.
    cursor_bands = [
        (_LONGDATED_CURSOR_KEY, _longdated_cursor, longdated_tickers),
        (_STATUS_SYNC_CURSOR_KEY, _status_sync_cursor, status_sync_tickers),
        (_RETRACTED_OPEN_CURSOR_KEY, _retracted_open_cursor, retracted_open_tickers),
    ]
    if _use_tail_cursor:
        cursor_bands.append((_cursor_key, _last_cursor, tail_tickers))
    cursor_positions = dict.fromkeys((key for key, _, _ in cursor_bands), 0)
    for key, previous_cursor, band in cursor_bands:
        if not band and previous_cursor:
            _rc.delete(key)
            logger.info("Kalshi winner backfill: cursor %s wrapped", key)

    stats["fresh_selected"] = len(fresh_tickers)
    stats["expiring_selected"] = len(expiring_tickers)
    stats["tail_selected"] = len(tail_tickers)
    stats["early_selected"] = len(early_tickers)
    stats["longdated_selected"] = len(longdated_tickers)
    stats["status_sync_selected"] = len(status_sync_tickers)
    stats["retracted_open_selected"] = len(retracted_open_tickers)

    # #1853: band 7 is fetched right after band 1 and BEFORE the tail. A phase
    # that dies on its wall (#4740) loses the end of this list, and the markets
    # about to become unprovable must not be the ones it loses.
    tickers = fresh_tickers + [t for t in expiring_tickers if t not in fresh_set]
    _selected = set(tickers)
    tickers += [t for t in tail_tickers if t not in _selected]
    _selected = set(tickers)
    tickers += [t for t in early_tickers if t not in _selected]
    _selected = set(tickers)
    tickers += [t for t in longdated_tickers if t not in _selected]
    # The de-dup is belt-and-braces, not the disjointness argument: band 5 is
    # disjoint from all four above by its WHERE clause (see its docstring), and
    # this line would be a no-op even if it were deleted. It is here because
    # every other band has it and a reader should not have to wonder why one
    # band is different.
    _selected = set(tickers)
    tickers += [t for t in status_sync_tickers if t not in _selected]
    _selected = set(tickers)
    tickers += [t for t in retracted_open_tickers if t not in _selected]

    if not tickers:
        logger.info("Kalshi winner backfill: nothing to do")
        stats["terminal"] = "complete"
        return stats

    logger.info(
        "Kalshi winner backfill: %d tickers to look up "
        "(%d just-settled, %d expiring-ungraded, %d tail, %d early-settled, "
        "%d long-dated), selection took %.1fs",
        len(tickers),
        len(fresh_tickers),
        len(expiring_tickers),
        len(tail_tickers),
        len(early_tickers),
        len(longdated_tickers),
        selection_s,
    )

    # A shared ticker can be fetched in an earlier band. Each cursor walks its
    # own selection order and stops at the first unread or failed ticker.
    _ticker_pos = {t: i for i, t in enumerate(tickers)}
    failed_tickers: set[str] = set()

    def _committed_band_prefix(
        band: list[str], position: int, fetched_upto: int
    ) -> int:
        while position < len(band):
            ticker = band[position]
            if _ticker_pos[ticker] >= fetched_upto or ticker in failed_tickers:
                break
            position += 1
        return position

    def _advance_expiring_cursor(fetched_upto: int) -> None:
        """Move band 7 only through successful reads in committed batches."""
        nonlocal _expiring_written
        if not _run_expiring_band or not expiring_rows:
            return
        k = (
            _committed_band_prefix(expiring_tickers, _expiring_written + 1, fetched_upto)
            - 1
        )
        if k <= _expiring_written:
            return
        if _expiring_full:
            _rc.setex(
                _EXPIRING_UNGRADED_CURSOR_KEY,
                86400 * 14,
                _encode_expiring_cursor(expiring_rows[k][1], expiring_rows[k][0]),
            )
        elif k == len(expiring_rows) - 1 and _expiring_cursor is not None:
            _rc.delete(_EXPIRING_UNGRADED_CURSOR_KEY)
            logger.info(
                "Kalshi winner backfill: expiring-ungraded cursor wrapped, will restart next run"
            )
        else:
            return
        _expiring_written = k

    committed_batches = 0
    fatal_error = False
    service = KalshiAPIService()
    pre_commit_counts: dict[str, int] = {}
    try:
        sem = asyncio.Semaphore(5)

        async def _fetch(ticker):
            async with sem:
                return ticker, await service.get_event(ticker)

        # #1853: the archive arm. DORMANT by default (`archive_requests=0`): a
        # deploy changes nothing, and turning it on is an explicit caller choice.
        from app.tasks.kalshi_resolution_sweep import (
            ArchiveBudget,
            read_archived_event_legs,
        )

        archive_budget = ArchiveBudget(requests_left=max(0, int(archive_requests)))

        batch_size = 100
        for batch_start in range(0, len(tickers), batch_size):
            batch = tickers[batch_start : batch_start + batch_size]
            async with _settlement_budget(deadline):
                fetched = await asyncio.gather(
                    *[_fetch(t) for t in batch], return_exceptions=True
                )
            results = []
            for ticker, response in zip(batch, fetched):
                if isinstance(response, asyncio.CancelledError):
                    raise response
                if isinstance(response, Exception):
                    # A failed read proves neither absence nor an empty archive.
                    # Keep healthy siblings grading and retain the refusal reason.
                    failed_tickers.add(ticker)
                    stats["tickers_queried"] += 1
                    stats["api_errors"] += 1
                    reason = getattr(response, "reason", type(response).__name__)
                    failure = f"{ticker}: {reason}"
                    stats["errors"].append(failure)
                    logger.warning("Kalshi winner backfill event read failed: %s", failure)
                    continue
                results.append(response)

            # #1853: an event the live read FOUND but returned legless has moved
            # its markets to the archive tier; the price-crown fallback below can
            # grade it only when every leg sits at an extreme, so a 0.47 leg the
            # venue finalized stays ungraded forever. Read the archive for those
            # events now — before any session opens, so no transaction idles on
            # the network — through #2722's exact-event primitive: exhausted,
            # every leg naming the event, no repeated ticker, or no legs at all.
            archived: dict[str, list] = {}
            for event_ticker, event_data in results:
                if not event_data or event_data.get("markets"):
                    continue
                if archive_budget.requests_left <= 0 and archive_budget.tripped is None:
                    break
                async with _settlement_budget(deadline):
                    legs, outcome = await read_archived_event_legs(
                        service, event_ticker, archive_budget
                    )
                stats["archive_reads"][outcome] = stats["archive_reads"].get(outcome, 0) + 1
                if outcome == "read":
                    archived[event_ticker] = legs

            pre_commit_counts = {
                key: stats.get(key, 0)
                for key in (
                    "winners_set",
                    "losers_set",
                    "unchanged_skipped",
                    "not_found",
                    "fresh_graded",
                    "fresh_unchanged",
                    "expiring_graded",
                    "archive_graded",
                    "status_resolved",
                    "ungraded_price_withdrawn",
                )
            }
            # What this batch read to no effect; counted only once it commits.
            batch_quiet: dict[str, int] = {}
            async with _settlement_budget(deadline), get_task_session() as session:
                for event_ticker, event_data in results:
                    stats["tickers_queried"] += 1

                    if not event_data:
                        stats["api_miss"] += 1
                        batch_quiet[event_ticker] = _FRESH_REST_FINAL_S
                        continue

                    stats["events_found"] += 1
                    nested = event_data.get("markets") or []

                    if not nested and event_ticker in archived:
                        # Graded from the archive ONLY: no price-crown guess, no
                        # price withdrawal, no status flip — #2722 owns status.
                        await _grade_from_archive(
                            session, event_ticker, archived[event_ticker], stats,
                            dry_run=dry_run,
                            expiring=event_ticker in expiring_set,
                        )
                        continue

                    if not nested:
                        stats.setdefault("no_markets", 0)
                        stats["no_markets"] += 1

                    api_tickers = {
                        m.get("ticker", "") for m in nested if m.get("ticker")
                    }
                    db_result = await session.execute(
                        text("""
                            SELECT fo.external_id, fo.resolution_source
                            FROM futures_outcomes fo
                            JOIN futures_markets fm ON fo.market_id = fm.id
                            WHERE fm.source = 'kalshi'
                              AND fm.external_id = :event_ticker
                              AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                            LIMIT 5
                        """),
                        {"event_ticker": event_ticker},
                    )
                    unresolved = db_result.all()
                    if unresolved:
                        for ur in unresolved:
                            if ur[0] not in api_tickers:
                                mismatches = stats.setdefault("ticker_mismatches", [])
                                if len(mismatches) < 10:
                                    mismatches.append(
                                        {
                                            "event_ticker": event_ticker,
                                            "db_outcome_ext_id": ur[0],
                                            "db_resolution_source": ur[1],
                                            "api_tickers": list(api_tickers)[:3],
                                        }
                                    )

                    # For events with no API markets, try to resolve from
                    # current_probability directly (the data is in our DB)
                    if not nested:
                        resolve_r = await session.execute(
                            text("""
                                WITH market_check AS (
                                    SELECT fm.id AS market_id
                                    FROM futures_markets fm
                                    JOIN futures_outcomes fo ON fo.market_id = fm.id
                                    WHERE fm.source = 'kalshi'
                                      AND fm.external_id = :event_ticker
                                      AND fm.status = 'resolved'
                                    GROUP BY fm.id, fm.mutually_exclusive
                                    HAVING SUM(CASE WHEN fo.is_winner
                                               AND fo.resolution_source NOT IN
                                                   """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                                               THEN 1 ELSE 0 END) = 0
                                       AND COUNT(*) FILTER (
                                           WHERE fo.current_probability >= 0.95
                                              OR fo.current_probability <= 0.05
                                       ) = COUNT(*)
                                       AND COUNT(*) >= 1
                                       -- CAL-P006 (#1527): same single-winner
                                       -- guard as the other two price-crowners.
                                       -- Kalshi mutex events are the same shape
                                       -- of risk; three graders, one rule.
                                       AND """ + INCOHERENT_FIELD_HAVING_SQL + """
                                )
                                UPDATE futures_outcomes fo
                                SET is_winner = (fo.current_probability >= 0.95),
                                    resolution_source = 'clean_resolution',
                                    last_updated = NOW()
                                FROM market_check mc
                                WHERE fo.market_id = mc.market_id
                                  AND fo.current_probability IS NOT NULL
                                  -- #8132: this branch fires precisely BECAUSE
                                  -- the venue answered with no markets, i.e.
                                  -- after the purge — so it is the least
                                  -- informed writer in the file and must not
                                  -- stamp over a leg the venue itself graded,
                                  -- nor over a retraction. The CTE above vets
                                  -- the MARKET; only this vets the LEG.
                                  AND COALESCE(fo.resolution_source, '') NOT IN """ + PRICE_CROWN_PROTECTED_SOURCES_SQL + """
                                RETURNING fo.is_winner
                            """),
                            {"event_ticker": event_ticker},
                        )
                        fallback_rows = resolve_r.all()
                        for r in fallback_rows:
                            if r[0]:
                                stats["winners_set"] += 1
                            else:
                                stats["losers_set"] += 1

                    # #7987: legs the venue settled on a NUMBER, whose fossil
                    # price outlives the verdict we correctly refuse to invent.
                    # Collected here and written once after the loop, in the
                    # shape the three sibling graders already use for their own
                    # bulk writes.
                    yes_tickers: list[str] = []
                    no_tickers: list[str] = []
                    withdraw_tickers: list[str] = []

                    for market_data in nested:
                        ticker = market_data.get("ticker", "")
                        result = market_data.get("result")

                        if not ticker:
                            continue
                        # CAL-P053: three states, not two. `result == "yes"`
                        # mapped "" and "scalar" onto "this outcome lost" and
                        # wrote it as api_settlement — the top authority rung,
                        # which nothing may later overwrite. Measured in
                        # production: whole markets recorded all-losers while
                        # the venue had them finalized on a scalar.
                        is_winner = kms.gradeable_winner(
                            market_data.get("status"), result
                        )
                        if is_winner is None:
                            if result is None or str(result).strip() == "":
                                stats["no_result"] += 1
                            else:
                                stats["ungradeable_result"] = (
                                    stats.get("ungradeable_result", 0) + 1
                                )
                                samples = stats.setdefault(
                                    "ungradeable_result_samples", []
                                )
                                if len(samples) < 5:
                                    samples.append(
                                        {
                                            "market_ticker": ticker,
                                            "status": market_data.get("status"),
                                            "result": str(result)[:20],
                                        }
                                    )
                            # #7987 — THE REFUSAL ABOVE IS RIGHT; THE PRICE
                            # SURVIVING IT IS NOT. Asked through the shared
                            # predicate so all four graders admit exactly the
                            # same population: the venue has DECLARED (finalized
                            # or determined) and the declaration is one we cannot
                            # map to a side. A `closed` market with no result is
                            # still trading and is deliberately not in it.
                            if kms.settled_without_verdict(
                                market_data.get("status"), result
                            ):
                                withdraw_tickers.append(ticker)
                            continue

                        if is_winner:
                            yes_tickers.append(ticker)
                        else:
                            no_tickers.append(ticker)

                    # #14183: batch each event's explicit yes/no grades (at most
                    # one UPDATE per side). When every venue market is terminal,
                    # skip unchanged rows so settled timestamps freeze while
                    # preserving corrections and price_changed_at stamps; on a
                    # still-open market keep co-observing early-settled legs in
                    # the same batched write so `stale_observation_keys` does not
                    # age them out behind active siblings.
                    event_all_terminal = bool(
                        kms.all_terminal(m.get("status") for m in nested)
                    )
                    rest = _fresh_rest_seconds(nested)
                    if rest is not None:
                        batch_quiet[event_ticker] = rest
                    if not dry_run:
                        for grade_winner, raw_side_tickers in (
                            (True, yes_tickers),
                            (False, no_tickers),
                        ):
                            side_tickers = list(dict.fromkeys(raw_side_tickers))
                            if not side_tickers:
                                continue
                            target_prob = 1.0 if grade_winner else 0.0
                            where_clauses = [
                                FuturesOutcome.external_id.in_(side_tickers),
                                FuturesOutcome.market_id.in_(
                                    select(FuturesMarket.id).where(
                                        FuturesMarket.source == "kalshi",
                                        FuturesMarket.external_id == event_ticker,
                                    )
                                ),
                            ]
                            if event_all_terminal:
                                where_clauses.append(
                                    or_(
                                        FuturesOutcome.is_winner.is_distinct_from(
                                            grade_winner
                                        ),
                                        FuturesOutcome.resolution_source.is_distinct_from(
                                            "api_settlement"
                                        ),
                                        FuturesOutcome.current_probability.is_distinct_from(
                                            target_prob
                                        ),
                                        FuturesOutcome.current_american_odds.is_not(
                                            None
                                        ),
                                    )
                                )
                            updated = await session.execute(
                                update(FuturesOutcome)
                                .where(*where_clauses)
                                .values(
                                    is_winner=grade_winner,
                                    resolution_source="api_settlement",
                                    last_updated=func.now(),
                                    # #5246 / CERT-2637: this is a LIVE grader.
                                    **settled_price_values(grade_winner),
                                    price_changed_at=price_changed_at_value(
                                        FuturesOutcome.current_probability,
                                        FuturesOutcome.price_changed_at,
                                        target_prob,
                                    ),
                                )
                            )
                            changed = updated.rowcount or 0
                            if changed > 0:
                                batch_quiet.pop(event_ticker, None)
                                if grade_winner:
                                    stats["winners_set"] += changed
                                else:
                                    stats["losers_set"] += changed
                                # #4057: the recency band's OWN receipt. The shared
                                # winners/losers counters cannot answer "did the
                                # thing that settled tonight get graded tonight" —
                                # they are dominated by the 71k-ticker tail.
                                if event_ticker in fresh_set:
                                    stats["fresh_graded"] += changed
                                # #1853: band 7's receipt, same shape.
                                if event_ticker in expiring_set:
                                    stats["expiring_graded"] += changed
                            if changed != len(side_tickers):
                                existing_res = await session.execute(
                                    select(FuturesOutcome.external_id).where(
                                        FuturesOutcome.external_id.in_(side_tickers),
                                        FuturesOutcome.market_id.in_(
                                            select(FuturesMarket.id).where(
                                                FuturesMarket.source == "kalshi",
                                                FuturesMarket.external_id
                                                == event_ticker,
                                            )
                                        ),
                                    )
                                )
                                found_ids = {
                                    row[0] for row in (existing_res.all() or [])
                                }
                                missing = [
                                    t for t in side_tickers if t not in found_ids
                                ]
                                unchanged = max(
                                    0, (len(side_tickers) - len(missing)) - changed
                                )
                                stats["unchanged_skipped"] += unchanged
                                if event_ticker in fresh_set:
                                    stats["fresh_unchanged"] += unchanged
                                if missing:
                                    stats["not_found"] += len(missing)
                                    samples = stats.setdefault(
                                        "not_found_samples", []
                                    )
                                    result_label = "yes" if grade_winner else "no"
                                    for missing_ticker in missing:
                                        if len(samples) >= 5:
                                            break
                                        samples.append(
                                            {
                                                "event_ticker": event_ticker,
                                                "market_ticker": missing_ticker,
                                                "result": result_label,
                                            }
                                        )

                    # --- #7987: AND A LEG IT ANSWERED ON A NUMBER KEEPS NO PRICE ---
                    #
                    # Placed BEFORE the status flip below on purpose: the flip is
                    # what makes the frontend treat this board as settled, and a
                    # board must never become settled while still holding a live
                    # -looking number on a question it has answered. On a board
                    # already `resolved` (the common case — the specimen's was)
                    # the flip writes 0 rows and this still runs, which is why it
                    # is not nested inside it.
                    #
                    # Idempotent by its own WHERE, so the ~every-6h re-visit of a
                    # board that stays in band 1 for three days writes 0 rows
                    # after the first pass.
                    if not dry_run and withdraw_tickers:
                        withdrawn = await session.execute(
                            text(ungraded_settlement_withdraw_sql()),
                            {"tickers": withdraw_tickers},
                        )
                        stats["ungraded_price_withdrawn"] = stats.get(
                            "ungraded_price_withdrawn", 0
                        ) + (withdrawn.rowcount or 0)

                    # --- #7870: THE GRADE IS NOT THE STATUS ---
                    #
                    # The legs above are now graded, and for a reader that is
                    # still not a settled market. The whole frontend gates every
                    # settled affordance on `market.status` — `gradedWinner()`
                    # returns null unless `status === "resolved"` — and that gate
                    # is correct and is deliberately NOT loosened here: a stray
                    # `is_winner` must never let a live market claim a result.
                    # So the status has to follow the grade, from the same read.
                    #
                    # WHY THIS ROW NEEDS US. `futures_markets.status` is written
                    # to 'resolved' by two rails and #7857's specimen escapes
                    # both. `_poll_kalshi_markets` derives it from exactly this
                    # rule (`all_terminal(m.status for m in event.markets)`) on
                    # every poll — but polling is keyed on the SERIES, and when
                    # Kalshi RETIRES a series into a successor
                    # (`FEDHIKE` → `KXFEDHIKE`) `/markets?series_ticker=FEDHIKE`
                    # returns 0 markets in every status, so the poller goes dark
                    # on rows the venue has already answered (gotcha #33, one
                    # step on). The resolution-window sweep (CAL-P1019 / #2722)
                    # fires on `resolution_date`, which for that specimen is
                    # 2028-01-01. The grader's door, meanwhile, was never shut:
                    # `GET /events/FEDHIKE` answers 200 with three `finalized`
                    # markets, and we are holding that answer right now.
                    #
                    # SO THIS IS NOT A NEW POLICY — IT IS THE POLLER'S OWN RULE,
                    # REACHING THE ROWS THE POLLER CANNOT SEE. `all_terminal` is
                    # imported, not retyped, so the two can never drift; if
                    # `closed`'s known false positive (#1818 — terminal, but no
                    # result yet) is ever removed from `TERMINAL_STATUSES`, both
                    # call sites move together.
                    #
                    # MEASURED BEFORE BUILDING, at the venue (notice 26/27), on
                    # 2026-09-21 — because "flip status in bulk" is a serve-time
                    # change and `status` filters feed, search and the category
                    # pages. 173 Kalshi events read live:
                    #   * two random strata of our open-with-a-graded-leg
                    #     population — 52 and 69 readable events — produced
                    #     **0** flips. The gate does not blanket-flip: those
                    #     markets are genuinely mid-flight (a settled rung on a
                    #     live ladder is the common shape, e.g.
                    #     `KXYTVIEWSW-ARI26SEP20`, 4 finalized + 11 active).
                    #   * the 13 open markets already past their own
                    #     `resolution_date` — a census, not a sample — produced
                    #     **12**, every one of them fully `finalized` at the
                    #     venue and reading LIVE on the site: finished ITF
                    #     tennis matches, Rainbow Six games, and the day's
                    #     gold/silver/copper/brent/natgas settlement ladders.
                    #     The 13th (`KXT20MATCH-…`, 2 × `active`) was correctly
                    #     held.
                    # A gate that fires on 12 of 13 overdue rows and 0 of 121
                    # mid-flight ones is discriminating, which is the property
                    # worth having — the count is the smaller half of that.
                    #
                    # KNOWN RESIDUAL, NAMED RATHER THAN PAPERED OVER: an event
                    # the venue has otherwise finished but whose last leg is
                    # `inactive` (listed, never traded) is NOT all-terminal and
                    # does not flip — measured on `KXPGATOP20-BICA26` and
                    # `KXPGATOP5-BICA26`, 133 `finalized` + 1 `inactive` each.
                    # Widening `TERMINAL_STATUSES` to admit `inactive` is the
                    # wrong repair (it is the normal state of an unstarted
                    # market, 622 of 2,000 in the #1818 probe) and would need
                    # its own census. Filed, not fixed here.
                    #
                    # An event with NO markets cannot reach this branch:
                    # `all_terminal([])` is False on purpose — an absence is not
                    # a settlement (gotcha #53) — and 31 of the tickers probed
                    # above answered 200 with an empty market list, which is
                    # exactly the shape that rule exists for.
                    if not dry_run and event_all_terminal:
                        resolved = await session.execute(
                            update(FuturesMarket)
                            .where(
                                FuturesMarket.source == "kalshi",
                                FuturesMarket.external_id == event_ticker,
                                FuturesMarket.status != "resolved",
                                # #11334: "no longer offered" gives way to a result
                                # and to nothing else. All legs closed with no side
                                # named is why the listing was withdrawn; calling it
                                # settled here undid that half an hour later.
                                or_(
                                    FuturesMarket.status != "withdrawn",
                                    select(FuturesOutcome.id)
                                    .where(
                                        FuturesOutcome.market_id == FuturesMarket.id,
                                        FuturesOutcome.resolution_source.isnot(None),
                                        FuturesOutcome.resolution_source
                                        != RETRACTION_SOURCE,
                                    )
                                    .exists(),
                                ),
                            )
                            .values(
                                status="resolved",
                                # COALESCE, not NOW(): a market that was resolved
                                # once, reopened by a poll and is being resolved
                                # again keeps the first stamp. LINKLOSS-02 couples
                                # the stamp to the status in one statement for the
                                # same reason.
                                settled_at=func.coalesce(
                                    FuturesMarket.settled_at, func.now()
                                ),
                            )
                        )
                        if resolved.rowcount > 0:
                            stats["status_resolved"] += resolved.rowcount

                if not dry_run:
                    try:
                        await session.commit()
                        committed_batches += 1
                        quiet.update(batch_quiet)
                    except Exception as commit_err:
                        failed_tickers.update(batch)
                        await session.rollback()
                        stats.update(pre_commit_counts)
                        stats["commit_errors"] += 1
                        err_msg = f"commit batch {batch_start}: {commit_err}"
                        stats["errors"].append(err_msg)
                        logger.warning("Kalshi winner backfill %s", err_msg)
                pre_commit_counts = {}

            fetched_upto = batch_start + len(batch)
            _advance_expiring_cursor(fetched_upto)
            for key, _, band in cursor_bands:
                previous = cursor_positions[key]
                position = _committed_band_prefix(band, previous, fetched_upto)
                if position > previous:
                    _rc.setex(key, 86400 * 14, band[position - 1])
                    cursor_positions[key] = position

            logger.info(
                "Kalshi backfill: %d/%d tickers, %d found, %d winners, %d losers",
                min(batch_start + batch_size, len(tickers)),
                len(tickers),
                stats["events_found"],
                stats["winners_set"],
                stats["losers_set"],
            )

    except _SettlementDeadline:
        stats["errors"].append("batch deadline")
        stats["terminal"] = "partial"
        stats["terminal_reason"] = "batch_deadline"
        logger.warning("Kalshi winner backfill: deadline during fetch or grade")
    except Exception as e:
        fatal_error = True
        stats["errors"].append(str(e))
        logger.error("Kalshi winner backfill error: %s", e)
    finally:
        stats.update(pre_commit_counts)
        await service.close()

    if fast_lane_only and not dry_run:
        quiet = {t: rest for t, rest in quiet.items() if t in fresh_set}
        stats["fresh_quiet"] = len(quiet)
        _save_resting_events(_rc, resting, quiet, time.time())

    if "terminal" not in stats:
        all_fetches_failed = stats["tickers_queried"] > 0 and (
            stats["api_errors"] >= stats["tickers_queried"]
        )
        all_commits_failed = stats["commit_errors"] > 0 and committed_batches == 0
        if fatal_error or all_fetches_failed or all_commits_failed:
            stats["terminal"] = "failed"
        elif stats["errors"]:
            stats["terminal"] = "partial"
        else:
            stats["terminal"] = "complete"

    logger.info(
        "Kalshi winner backfill: %d queried, %d found, %d api_miss, "
        "%d winners, %d losers, %d not_found, %d errors "
        "(just-settled band: %d selected, %d outcomes graded, %d unchanged; "
        "%d events resting, %d more with nothing new; "
        "status-sync band: %d selected; "
        "%d market(s) flipped to resolved)",
        stats["tickers_queried"],
        stats["events_found"],
        stats["api_miss"],
        stats["winners_set"],
        stats["losers_set"],
        stats["not_found"],
        len(stats["errors"]),
        stats["fresh_selected"],
        stats["fresh_graded"],
        stats["fresh_unchanged"],
        stats["fresh_resting"],
        stats["fresh_quiet"],
        # #7870 band 5: the selection count is the half that proves the band is
        # ARMED. `status_resolved` alone cannot — it reads 0 both when the band
        # asked about 50 rows the venue has not finished (correct, the common
        # case: 723 of 736 by census) and when the band selected nothing at all
        # (broken). Two counters, because they are two different questions.
        stats["status_sync_selected"],
        # #7870: on its own, because a pass that graded legs and flipped nothing
        # is exactly the #7857 failure — the grade landing while the page stays
        # live — and the winners/losers counters cannot tell it apart.
        stats["status_resolved"],
    )
    return stats


async def _backfill_kalshi_winners_targeted(limit: int = 2000):
    """Resolve Kalshi outcomes by looking up SPECIFIC event tickers that need work.

    Instead of paginating ALL settled markets (millions of pages), queries
    the DB for event tickers with pass2_guess outcomes, then looks up each
    via GET /markets?event_ticker=X&status=settled to get the result field.
    O(events needing work) not O(all settled events).
    """
    import asyncio
    from app.services.kalshi_api import KalshiAPIService
    from app.tasks.redis_state import get_redis_client

    _rc = get_redis_client()
    _cursor_key = "bainluck:kalshi_targeted_cursor"
    _raw = _rc.get(_cursor_key)
    _last_cursor = _raw.decode() if isinstance(_raw, bytes) else (_raw or "")

    stats = {
        "tickers_queried": 0,
        "markets_found": 0,
        "winners_set": 0,
        "losers_set": 0,
        "api_empty": 0,
        # #4604. Declared up front, not `setdefault`-ed at the write site: an
        # ungradeable venue state is a POPULATION this task must keep visible,
        # and a counter that only exists once it fires reports nothing on the
        # pass where it never fired — which reads identically to a pass that
        # had none. `gradeable_winner` returning None is the whole reason this
        # grader is safe now, so it is the one number worth always emitting.
        "no_result": 0,
        "ungradeable_result": 0,
        "errors": [],
    }

    async with get_task_session() as session:
        result = await session.execute(
            text("""
                SELECT DISTINCT fm.external_id
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.source = 'kalshi'
                  AND fm.status = 'resolved'
                  AND fm.external_id > :cursor
                  AND fo.resolution_source IN """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                ORDER BY fm.external_id ASC
                LIMIT :limit
            """),
            {"cursor": _last_cursor, "limit": limit},
        )
        event_tickers = [r[0] for r in result.all()]

    if not event_tickers:
        if _last_cursor:
            _rc.delete(_cursor_key)
            logger.info("Kalshi targeted backfill: cursor wrapped")
        return stats

    _rc.setex(_cursor_key, 86400 * 14, event_tickers[-1])
    logger.info(
        "Kalshi targeted backfill: %d event tickers to look up", len(event_tickers)
    )

    service = KalshiAPIService()
    try:
        sem = asyncio.Semaphore(5)

        async def _fetch_markets(event_ticker):
            async with sem:
                try:
                    markets, _ = await service.get_markets(
                        status="settled",
                        event_ticker=event_ticker,
                        limit=100,
                    )
                    return event_ticker, markets
                except Exception:
                    return event_ticker, []

        batch_size = 100
        for batch_start in range(0, len(event_tickers), batch_size):
            batch = event_tickers[batch_start : batch_start + batch_size]
            results = await asyncio.gather(*[_fetch_markets(t) for t in batch])

            yes_tickers = []
            no_tickers = []
            withdraw_tickers: list[str] = []  # #7987
            for event_ticker, markets in results:
                stats["tickers_queried"] += 1
                if not markets:
                    stats["api_empty"] += 1
                    continue
                stats["markets_found"] += len(markets)
                for mkt in markets:
                    ticker = mkt.get("ticker", "")
                    result_val = mkt.get("result")
                    if not ticker:
                        continue
                    # #4604. The THIRD grader in this file, and the one CAL-P053
                    # missed — `result_val is None` skips only a missing field,
                    # and Kalshi sends the empty STRING for a market it has not
                    # called, so `""` and `"scalar"` both reached the `else` and
                    # were written as `is_winner=false / api_settlement`, the
                    # rung `resolution_authority.is_downgrade` protects from any
                    # later correction. Its two siblings above already defer;
                    # this one asked the raw field instead of the judgment.
                    #
                    # Latent rather than leaking when found: the venue honours
                    # this call's `status=settled` filter (read live 2026-09-09
                    # against `KXIPOOPENAI` — 2 markets returned, both
                    # `finalized`/`no`), so nothing ungradeable came back. The
                    # write is permanent by construction, so "the filter has
                    # always held" is not a reason to keep asking.
                    won = kms.gradeable_winner(mkt.get("status"), result_val)
                    if won is None:
                        if result_val is None or str(result_val).strip() == "":
                            stats["no_result"] += 1
                        else:
                            stats["ungradeable_result"] += 1
                        # #7987, the same clause as the sibling graders. Latent
                        # here rather than leaking, for the reason the comment
                        # above gives (this call's `status=settled` filter has
                        # so far returned only `finalized`/`yes|no`) — but the
                        # ship is that no grader leaves a fossil behind, and a
                        # filter that has always held is not a reason to be the
                        # one path that would.
                        if kms.settled_without_verdict(mkt.get("status"), result_val):
                            withdraw_tickers.append(ticker)
                        continue
                    if won:
                        yes_tickers.append(ticker)
                    else:
                        no_tickers.append(ticker)

            if yes_tickers or no_tickers or withdraw_tickers:
                async with get_task_session() as session:
                    if yes_tickers:
                        r = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET is_winner = true, resolution_source = 'api_settlement', last_updated = NOW(),
                                    """ + settled_price_set_sql(SETTLED_YES_PRICE) + """
                                FROM futures_markets fm
                                WHERE fo.market_id = fm.id
                                  AND fm.source = 'kalshi'
                                  AND fo.external_id = ANY(:tickers)
                                  AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                            """),
                            {"tickers": yes_tickers},
                        )
                        stats["winners_set"] += r.rowcount
                    if no_tickers:
                        r = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET is_winner = false, resolution_source = 'api_settlement', last_updated = NOW(),
                                    """ + settled_price_set_sql(SETTLED_NO_PRICE) + """
                                FROM futures_markets fm
                                WHERE fo.market_id = fm.id
                                  AND fm.source = 'kalshi'
                                  AND fo.external_id = ANY(:tickers)
                                  AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                            """),
                            {"tickers": no_tickers},
                        )
                        stats["losers_set"] += r.rowcount
                    if withdraw_tickers:  # #7987
                        r = await session.execute(
                            text(ungraded_settlement_withdraw_sql()),
                            {"tickers": withdraw_tickers},
                        )
                        stats["ungraded_price_withdrawn"] = stats.get(
                            "ungraded_price_withdrawn", 0
                        ) + (r.rowcount or 0)
                    await session.commit()

            logger.info(
                "Kalshi targeted: %d/%d tickers, %d markets, %d winners, %d losers, %d empty",
                min(batch_start + batch_size, len(event_tickers)),
                len(event_tickers),
                stats["markets_found"],
                stats["winners_set"],
                stats["losers_set"],
                stats["api_empty"],
            )
    except Exception as e:
        stats["errors"].append(str(e)[:200])
    finally:
        await service.close()

    return stats


async def _backfill_kalshi_winners_via_markets(limit: int = 10000):
    """Resolve Kalshi outcomes by paginating the markets API directly.

    The per-event API returns empty markets for old events. The markets
    API (GET /markets?status=settled) returns all settled markets with
    result fields. Paginates with cursor persistence, 1000 markets/page,
    and batch-updates outcomes. Much faster than the per-event approach
    for the 48K outcomes the per-event API can't reach.
    """
    import asyncio
    from app.services.kalshi_api import KalshiAPIService
    from app.tasks.redis_state import get_redis_client

    _rc = get_redis_client()
    _cursor_key = "bainluck:kalshi_markets_winner_cursor"
    _raw = _rc.get(_cursor_key)
    cursor = _raw.decode() if isinstance(_raw, bytes) else (_raw or None)

    stats = {
        "pages": 0,
        "markets_scanned": 0,
        "winners_set": 0,
        "losers_set": 0,
        "no_result": 0,
        "errors": [],
    }

    service = KalshiAPIService()
    try:
        total_resolved = 0
        for _ in range(limit // 1000 + 1):
            try:
                markets, cursor = await service.get_markets(
                    status="settled",
                    limit=1000,
                    cursor=cursor,
                )
            except Exception as e:
                stats["errors"].append(str(e)[:200])
                break

            stats["pages"] += 1
            if not markets:
                _rc.delete(_cursor_key)
                break

            yes_tickers = []
            no_tickers = []
            withdraw_tickers: list[str] = []  # #7987
            for mkt in markets:
                stats["markets_scanned"] += 1
                ticker = mkt.get("ticker", "")
                result = mkt.get("result")
                if not ticker:
                    continue
                # CAL-P053: same three-state mapper as the sibling grader above.
                # This site is the one that batches tickers, so an unmappable
                # result silently joined `no_tickers` — a bulk write of losses
                # the venue never declared.
                won = kms.gradeable_winner(mkt.get("status"), result)
                if won is None:
                    if result is None or str(result).strip() == "":
                        stats["no_result"] += 1
                    else:
                        stats["ungradeable_result"] = (
                            stats.get("ungradeable_result", 0) + 1
                        )
                    # #7987 — same clause as the sibling graders.
                    if kms.settled_without_verdict(mkt.get("status"), result):
                        withdraw_tickers.append(ticker)
                    continue
                if won:
                    yes_tickers.append(ticker)
                else:
                    no_tickers.append(ticker)

            if yes_tickers or no_tickers or withdraw_tickers:
                async with get_task_session() as session:
                    if yes_tickers:
                        r = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET is_winner = true,
                                    resolution_source = 'api_settlement',
                                    last_updated = NOW(),
                                    """ + settled_price_set_sql(SETTLED_YES_PRICE) + """
                                FROM futures_markets fm
                                WHERE fo.market_id = fm.id
                                  AND fm.source = 'kalshi'
                                  AND fo.external_id = ANY(:tickers)
                                  AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                            """),
                            {"tickers": yes_tickers},
                        )
                        stats["winners_set"] += r.rowcount

                    if no_tickers:
                        r = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET is_winner = false,
                                    resolution_source = 'api_settlement',
                                    last_updated = NOW(),
                                    """ + settled_price_set_sql(SETTLED_NO_PRICE) + """
                                FROM futures_markets fm
                                WHERE fo.market_id = fm.id
                                  AND fm.source = 'kalshi'
                                  AND fo.external_id = ANY(:tickers)
                                  AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                            """),
                            {"tickers": no_tickers},
                        )
                        stats["losers_set"] += r.rowcount

                    if withdraw_tickers:  # #7987
                        r = await session.execute(
                            text(ungraded_settlement_withdraw_sql()),
                            {"tickers": withdraw_tickers},
                        )
                        stats["ungraded_price_withdrawn"] = stats.get(
                            "ungraded_price_withdrawn", 0
                        ) + (r.rowcount or 0)

                    await session.commit()
                    total_resolved += stats["winners_set"] + stats["losers_set"]

            if cursor:
                _rc.setex(_cursor_key, 86400 * 14, cursor)
            else:
                _rc.delete(_cursor_key)
                break

            await asyncio.sleep(0.3)

    except Exception as e:
        stats["errors"].append(str(e)[:200])
    finally:
        await service.close()

    logger.info(
        "Kalshi markets backfill: %d pages, %d scanned, %d winners, %d losers",
        stats["pages"],
        stats["markets_scanned"],
        stats["winners_set"],
        stats["losers_set"],
    )
    return stats


def _detect_golf_market_type(name: str) -> str | None:
    """Detect golf market type from market name or external_id."""
    lower = name.lower()
    if re.search(r"winner|champion(?!ship)", lower):
        return "win"
    if "top 5" in lower or "top five" in lower:
        return "top_5"
    if "top 10" in lower or "top ten" in lower:
        return "top_10"
    if "top 20" in lower or "top twenty" in lower:
        return "top_20"
    if re.search(r"make.*cut|to make the cut", lower):
        return "make_cut"
    if re.search(r"head.to.head|h2h|matchup.*vs|vs\.", lower):
        return "h2h"
    return None


async def _resolve_kalshi_golf_from_datagolf():
    """Resolve Kalshi golf markets using DataGolf leaderboard results.

    Reuses existing cross-source matching from routes/golf.py:
    - _normalize_tournament() for tournament matching
    - _match_key() for player name matching
    - _datagolf_check_placement() for position → is_winner

    #13985: a tournament has the same name every year and this pass writes over any
    grade it finds, so a market is only read against the leaderboard of the year its own
    dates name. One with no such year is left as it is, graded or not.
    """
    from app.routes.golf import _normalize_tournament, _match_key

    stats = {
        "matched_tournaments": 0,
        "resolved_outcomes": 0,
        "no_tournament_match": 0,
        # #13985: the name matched, but only a leaderboard from another year.
        "other_year_refused": 0,
        "no_player_match": 0,
        "skipped_type": 0,
        # #8132: a leg already graded by an authority this pass may not
        # supersede. Counted so a pass that writes nothing is legible as a
        # guard holding rather than as a leaderboard we failed to read.
        "protected_legs_refused": 0,
        "errors": [],
    }

    try:
        async with get_task_session() as session:
            # 1. Build tournament → leaderboard lookup from DataGolf
            dg_result = await session.execute(
                text("""
                    SELECT name, commence_time, market_metadata
                    FROM futures_markets
                    WHERE source = 'datagolf'
                      AND status = 'resolved'
                      AND market_metadata IS NOT NULL
                      AND commence_time IS NOT NULL
                      AND external_id LIKE :pattern
                """),
                {"pattern": "%:win"},
            )
            # name → [(first day, leaderboard)], one per year it was played
            tournament_leaderboards: dict[str, list[tuple]] = {}
            for row in dg_result.all():
                metadata = row.market_metadata or {}
                leaderboard = metadata.get("leaderboard")
                if not leaderboard:
                    continue
                key = _normalize_tournament(row.name)
                if key != "other":
                    tournament_leaderboards.setdefault(key, []).append(
                        (row.commence_time, leaderboard)
                    )

            if not tournament_leaderboards:
                logger.info("Golf cross-ref: no DataGolf tournaments with leaderboards")
                return stats

            logger.info(
                "Golf cross-ref: %d DataGolf tournaments available",
                len(tournament_leaderboards),
            )

            # 2. Find stuck Kalshi golf markets (including ones with WRONG is_winner
            # from Pass 2's arbitrary pick — use max(current_prob) < 0.90 as signal)
            kalshi_result = await session.execute(text("""
                    SELECT fm.id, fm.name, fm.external_id,
                           fm.commence_time, fm.resolution_date
                    FROM futures_markets fm
                    WHERE fm.source = 'kalshi'
                      AND fm.status = 'resolved'
                      AND fm.llm_sport_category = 'golf'
                """))
            kalshi_markets = kalshi_result.all()

            for row in kalshi_markets:
                # Determine market type from name (external_id is the market
                # name for Kalshi golf, not a ticker prefix)
                market_type = _detect_golf_market_type(
                    row.name or row.external_id or ""
                )
                if not market_type:
                    stats["skipped_type"] += 1
                    continue

                # Match tournament, then the year of it
                tournament_key = _normalize_tournament(row.name)
                played = tournament_leaderboards.get(tournament_key)
                if not played:
                    stats["no_tournament_match"] += 1
                    continue
                leaderboard = pick_edition(
                    played, row.commence_time, row.resolution_date
                )
                if leaderboard is None:
                    stats["other_year_refused"] += 1
                    continue

                stats["matched_tournaments"] += 1

                # Build player lookup: match_key → position
                player_positions: dict[str, str] = {}
                for entry in leaderboard:
                    pname = entry.get("name", "")
                    pos = entry.get("position")
                    if pname and pos is not None:
                        player_positions[_match_key(pname)] = str(pos)

                can_infer_absent = market_type in ("win", "top_5", "top_10", "top_20")

                # Get outcomes and resolve
                outcomes = await session.execute(
                    text(
                        "SELECT id, name FROM futures_outcomes WHERE market_id = :mid"
                    ),
                    {"mid": row.id},
                )

                all_outcomes = outcomes.all()

                if market_type == "h2h" and len(all_outcomes) == 2:
                    # H2H: compare the two players' positions
                    positions = []
                    for out in all_outcomes:
                        key = _match_key(out.name or "")
                        pos_str = player_positions.get(key)
                        if pos_str is None:
                            break
                        numeric = pos_str.strip().upper().lstrip("T")
                        try:
                            positions.append((out.id, int(numeric)))
                        except ValueError:
                            break
                    if len(positions) == 2:
                        winner_id = min(positions, key=lambda x: x[1])[0]
                        for oid, _ in positions:
                            h2h_result = await session.execute(
                                text(
                                    "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'game_score', last_updated = NOW() WHERE id = :oid AND COALESCE(resolution_source, '') NOT IN " + _GAME_SCORE_LEG_GUARD_SQL
                                ),
                                {"won": oid == winner_id, "oid": oid},
                            )
                            if h2h_result.rowcount:
                                stats["resolved_outcomes"] += 1
                            else:
                                stats["protected_legs_refused"] += 1
                    else:
                        stats["no_player_match"] += 2
                    continue

                for out in all_outcomes:
                    key = _match_key(out.name or "")
                    pos_str = player_positions.get(key)

                    if pos_str is None:
                        if can_infer_absent:
                            won = False
                        else:
                            stats["no_player_match"] += 1
                            continue
                    else:
                        won = _datagolf_check_placement(pos_str, market_type)
                        if won is None:
                            continue

                    await session.execute(
                        text(
                            "UPDATE futures_outcomes SET is_winner = :won, resolution_source = :src, last_updated = NOW() WHERE id = :oid"
                        ),
                        {"won": won, "oid": out.id, "src": "leaderboard"},
                    )
                    stats["resolved_outcomes"] += 1

            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Golf cross-ref error: %s", e)

    logger.info(
        "Golf cross-ref: %d tournaments matched, %d outcomes resolved, "
        "%d no_tournament, %d other_year_refused, %d no_player, %d skipped_type, "
        "%d protected_legs_refused, %d errors",
        stats["matched_tournaments"],
        stats["resolved_outcomes"],
        stats["no_tournament_match"],
        stats["other_year_refused"],
        stats["no_player_match"],
        stats["skipped_type"],
        stats["protected_legs_refused"],
        len(stats["errors"]),
    )
    return stats


# ---------------------------------------------------------------------------
# Regex for extracting round number from H2H / 3-ball market names
# e.g., "1st Round Head-to-Head: ..." → round 1
#        "3rd Round 3-Ball: ..." → round 3
# ---------------------------------------------------------------------------
_ROUND_RE = re.compile(
    r"(?:(\d)(?:st|nd|rd|th)\s+round)",
    re.I,
)


async def _resolve_golf_matchups_from_datagolf():
    """Resolve Kalshi H2H and 3-ball golf markets using DataGolf matchup data.

    The DataGolf historical-odds/matchups endpoint returns actual bet outcomes
    (bet_outcome_numeric: 1=won, 0=lost, -1=push) for head-to-head and 3-ball
    matchups. Each row contains player_name, opponent(s), and the outcome.

    Pipeline:
    1. Find unresolved Kalshi golf markets with H2H or 3-ball in the name
    2. Find each tournament's DataGolf event_ids from existing DataGolf markets
    3. Group them by tournament, using _normalize_tournament(), and by the year their
       own dates name (#13985: the name and the event_id are the same every year)
    4. One API call per tournament per book to get that year's matchup data
    5. Match Kalshi outcomes to DataGolf matchup rows using _match_key()
    6. Resolve is_winner from bet_outcome_numeric

    Efficiency: groups all markets by tournament FIRST, one API call per
    tournament, batch DB updates per tournament.
    """
    import asyncio
    from app.routes.golf import _normalize_tournament, _match_key
    from app.services.datagolf_api import DataGolfAPIService, normalize_player_name

    stats = {
        "markets_found": 0,
        "tournaments_grouped": 0,
        "tournaments_with_dg": 0,
        "api_calls": 0,
        "outcomes_resolved": 0,
        "winners_set": 0,
        "losers_set": 0,
        "pushes": 0,
        "no_dg_event": 0,
        "no_matchup_data": 0,
        "no_player_match": 0,
        "errors": [],
    }

    try:
        # Step 1: Find unresolved Kalshi golf H2H and 3-ball markets
        async with get_task_session() as session:
            result = await session.execute(text("""
                    SELECT fm.id, fm.name, fm.external_id, fm.event_id,
                           fm.commence_time, fm.resolution_date
                    FROM futures_markets fm
                    WHERE fm.source = 'kalshi'
                      AND fm.status = 'resolved'
                      AND fm.llm_sport_category = 'golf'
                      AND (
                          LOWER(fm.name) LIKE '%head-to-head%'
                          OR LOWER(fm.name) LIKE '%head to head%'
                          OR LOWER(fm.name) LIKE '%h2h%'
                          OR LOWER(fm.name) LIKE '%3-ball%'
                          OR LOWER(fm.name) LIKE '%3 ball%'
                          OR LOWER(fm.name) LIKE '%3ball%'
                          OR LOWER(fm.name) LIKE '%matchup%vs%'
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM futures_outcomes fo
                          WHERE fo.market_id = fm.id
                            AND fo.resolution_source = 'datagolf_matchup'
                      )
                """))
            markets = result.all()

        if not markets:
            logger.info(
                "Golf matchup resolution: nothing to do (0 unresolved H2H/3-ball markets)"
            )
            return stats

        stats["markets_found"] = len(markets)
        logger.info(
            "Golf matchup resolution: %d unresolved H2H/3-ball markets", len(markets)
        )

        # Step 2: Build tournament_key → [(first day, (DataGolf id, year))] lookup
        # from existing resolved DataGolf winner markets in our DB
        async with get_task_session() as session:
            dg_result = await session.execute(
                text("""
                    SELECT fm.name, fm.external_id, fm.commence_time
                    FROM futures_markets fm
                    WHERE fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fm.commence_time IS NOT NULL
                      AND fm.external_id LIKE :pattern
                """),
                {"pattern": "datagolf:%:%:win"},
            )
            dg_markets = dg_result.all()

        tourn_to_dg: dict[str, list[tuple[datetime, tuple[DataGolfId, int]]]] = {}
        for dg_row in dg_markets:
            dg_tourn_key = _normalize_tournament(dg_row.name or "")
            if dg_tourn_key == "other":
                continue
            dg_event = parse_datagolf_id(dg_row.external_id)
            if dg_event is not None:
                tourn_to_dg.setdefault(dg_tourn_key, []).append(
                    (dg_row.commence_time, (dg_event, dg_row.commence_time.year))
                )

        # Step 3: Group markets by tournament and the year their own dates name
        tournament_markets: dict[tuple, list] = {}
        for row in markets:
            tourn_key = _normalize_tournament(row.name or "")
            dg_info = pick_edition(
                tourn_to_dg.get(tourn_key, ()), row.commence_time, row.resolution_date
            )
            tournament_markets.setdefault((tourn_key, dg_info), []).append(row)

        stats["tournaments_grouped"] = len(tournament_markets)
        logger.info(
            "Golf matchup resolution: grouped into %d tournaments",
            len(tournament_markets),
        )

        # Step 4: For each tournament, fetch matchup data and resolve
        service = DataGolfAPIService()
        try:
            books_to_try = ["pinnacle", "bet365", "fanduel", "betmgm"]

            for (_, dg_info), tourn_market_rows in tournament_markets.items():
                if not dg_info:
                    stats["no_dg_event"] += len(tourn_market_rows)
                    continue

                dg_event, year = dg_info
                stats["tournaments_with_dg"] += 1

                # Fetch matchup data — try multiple books until we get data
                matchup_rows = None
                for book in books_to_try:
                    raw_rows = await service.get_historical_matchups(
                        tour=dg_event.tour,
                        event_id=dg_event.event_id,
                        # Unasked, DataGolf answers for a year of its own choosing.
                        year=year,
                        book=book,
                    )
                    stats["api_calls"] += 1
                    await asyncio.sleep(0.2)

                    if raw_rows:
                        # Filter to rows that have settlement outcomes
                        settled = [
                            r
                            for r in raw_rows
                            if r.get("bet_outcome_numeric") is not None
                            or r.get("bet_outcome") is not None
                        ]
                        if settled:
                            matchup_rows = settled
                            break

                if not matchup_rows:
                    stats["no_matchup_data"] += 1
                    continue

                # Build a lookup: (player_match_key, opponent_match_key) → outcome
                # Also track round numbers for round-specific matchups
                # DataGolf matchup rows typically contain:
                #   player_name, matchup_opponent (or opponent_name),
                #   bet_outcome_numeric (1=won, 0=lost, -1=push),
                #   round_num (for round-specific matchups)
                matchup_outcomes: dict[tuple, dict] = {}
                for mrow in matchup_rows:
                    player_name = normalize_player_name(mrow.get("player_name", ""))
                    # Try multiple field names for opponent
                    opponent_name = normalize_player_name(
                        mrow.get("matchup_opponent", "")
                        or mrow.get("opponent_name", "")
                        or mrow.get("opponent", "")
                    )
                    if not player_name or not opponent_name:
                        continue

                    player_key = _match_key(player_name)
                    opponent_key = _match_key(opponent_name)
                    if not player_key or not opponent_key:
                        continue

                    outcome_val = mrow.get("bet_outcome_numeric")
                    if outcome_val is None:
                        outcome_val = mrow.get("bet_outcome")
                    if outcome_val is None:
                        continue

                    try:
                        outcome_numeric = float(outcome_val)
                    except (ValueError, TypeError):
                        continue

                    round_num = mrow.get("round_num") or mrow.get("round")

                    # Key: (player, opponent, round_or_None)
                    lookup_key = (player_key, opponent_key, round_num)
                    matchup_outcomes[lookup_key] = {
                        "outcome": outcome_numeric,
                        "player": player_name,
                        "opponent": opponent_name,
                    }
                    # Also store without round for fallback
                    fallback_key = (player_key, opponent_key, None)
                    if fallback_key not in matchup_outcomes:
                        matchup_outcomes[fallback_key] = {
                            "outcome": outcome_numeric,
                            "player": player_name,
                            "opponent": opponent_name,
                        }

                if not matchup_outcomes:
                    stats["no_matchup_data"] += 1
                    continue

                # Resolve each market in this tournament
                async with get_task_session() as session:
                    for market_row in tourn_market_rows:
                        market_name = market_row.name or ""
                        market_type = _detect_golf_market_type(market_name)

                        # Extract round number from market name if present
                        round_match = _ROUND_RE.search(market_name)
                        market_round = (
                            int(round_match.group(1)) if round_match else None
                        )

                        # Load outcomes for this market
                        outcomes_result = await session.execute(
                            text("""
                                SELECT fo.id, fo.name, fo.is_winner
                                FROM futures_outcomes fo
                                WHERE fo.market_id = :mid
                            """),
                            {"mid": market_row.id},
                        )
                        outcomes = outcomes_result.all()

                        if market_type == "h2h" and len(outcomes) == 2:
                            # H2H: match two players against each other
                            o1, o2 = outcomes
                            k1 = _match_key(o1.name or "")
                            k2 = _match_key(o2.name or "")
                            if not k1 or not k2:
                                stats["no_player_match"] += 2
                                continue

                            # Look up (player1 vs player2) with round specificity
                            result_data = matchup_outcomes.get(
                                (k1, k2, market_round)
                            ) or matchup_outcomes.get((k1, k2, None))
                            if result_data:
                                outcome_num = result_data["outcome"]
                                if outcome_num == -1:
                                    # Push — both are losers (tie)
                                    stats["pushes"] += 1
                                    continue
                                o1_won = outcome_num == 1
                            else:
                                # Try reverse: player2 vs player1
                                result_data_rev = matchup_outcomes.get(
                                    (k2, k1, market_round)
                                ) or matchup_outcomes.get((k2, k1, None))
                                if result_data_rev:
                                    outcome_num = result_data_rev["outcome"]
                                    if outcome_num == -1:
                                        stats["pushes"] += 1
                                        continue
                                    o1_won = outcome_num == 0  # Reversed
                                else:
                                    stats["no_player_match"] += 2
                                    continue

                            # Set is_winner on both outcomes
                            for oid, won in [(o1.id, o1_won), (o2.id, not o1_won)]:
                                await session.execute(
                                    text("""
                                        UPDATE futures_outcomes
                                        SET is_winner = :won,
                                            resolution_source = 'datagolf_matchup',
                                            last_updated = NOW()
                                        WHERE id = :oid
                                    """),
                                    {"won": won, "oid": oid},
                                )
                                stats["outcomes_resolved"] += 1
                                if won:
                                    stats["winners_set"] += 1
                                else:
                                    stats["losers_set"] += 1

                        elif market_type == "3ball" and len(outcomes) == 3:
                            # 3-ball: three players, resolve each independently
                            # Find matchup outcomes for all pairwise combinations
                            # among the three players
                            outcome_keys = []
                            for o in outcomes:
                                k = _match_key(o.name or "")
                                outcome_keys.append((o.id, k, o.name))

                            if any(not k for _, k, _ in outcome_keys):
                                stats["no_player_match"] += 3
                                continue

                            # For 3-ball, DataGolf may have individual matchup
                            # rows per pair. The overall winner is the player
                            # who won the most pairwise matchups (or the one
                            # who beat both others). Try to find at least one
                            # pair resolved.
                            pair_results: dict[str, int] = {}  # player_key → wins
                            for _, pk, _ in outcome_keys:
                                pair_results[pk] = 0

                            found_any = False
                            for i, (_, ki, _) in enumerate(outcome_keys):
                                for j, (_, kj, _) in enumerate(outcome_keys):
                                    if i >= j:
                                        continue
                                    result_data = matchup_outcomes.get(
                                        (ki, kj, market_round)
                                    ) or matchup_outcomes.get((ki, kj, None))
                                    if result_data:
                                        outcome_num = result_data["outcome"]
                                        if outcome_num == 1:
                                            pair_results[ki] += 1
                                        elif outcome_num == 0:
                                            pair_results[kj] += 1
                                        found_any = True
                                    else:
                                        # Try reverse
                                        result_data_rev = matchup_outcomes.get(
                                            (kj, ki, market_round)
                                        ) or matchup_outcomes.get((kj, ki, None))
                                        if result_data_rev:
                                            outcome_num = result_data_rev["outcome"]
                                            if outcome_num == 1:
                                                pair_results[kj] += 1
                                            elif outcome_num == 0:
                                                pair_results[ki] += 1
                                            found_any = True

                            if not found_any:
                                stats["no_player_match"] += 3
                                continue

                            # Winner is the player with most pairwise wins
                            max_wins = max(pair_results.values())
                            if max_wins == 0:
                                stats["pushes"] += 1
                                continue

                            # Exactly one player should have the most wins
                            winners = [
                                k for k, v in pair_results.items() if v == max_wins
                            ]

                            for oid, pk, _ in outcome_keys:
                                won = pk in winners and len(winners) == 1
                                await session.execute(
                                    text("""
                                        UPDATE futures_outcomes
                                        SET is_winner = :won,
                                            resolution_source = 'datagolf_matchup',
                                            last_updated = NOW()
                                        WHERE id = :oid
                                    """),
                                    {"won": won, "oid": oid},
                                )
                                stats["outcomes_resolved"] += 1
                                if won:
                                    stats["winners_set"] += 1
                                else:
                                    stats["losers_set"] += 1

                        else:
                            # Unknown type or unexpected outcome count
                            continue

                    # Set event_id on matched markets for display on event pages
                    # Find any golf event associated with this tournament
                    event_result = await session.execute(
                        text("""
                            SELECT DISTINCT fm.event_id
                            FROM futures_markets fm
                            WHERE fm.source = 'datagolf'
                              AND fm.external_id LIKE :prefix
                              AND fm.event_id IS NOT NULL
                            LIMIT 1
                        """),
                        {"prefix": f"{dg_event.prefix}%"},
                    )
                    event_row = event_result.first()
                    if event_row and event_row.event_id:
                        for market_row in tourn_market_rows:
                            if market_row.event_id is None:
                                await session.execute(
                                    text("""
                                        UPDATE futures_markets
                                        SET event_id = :eid
                                        WHERE id = :mid AND event_id IS NULL
                                    """),
                                    {"eid": event_row.event_id, "mid": market_row.id},
                                )

                    await session.commit()

        finally:
            await service.close()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Golf matchup resolution error: %s", e)

    logger.info(
        "Golf matchup resolution: %d markets found, %d tournaments (%d with DG data), "
        "%d API calls, %d outcomes resolved (%d winners, %d losers, %d pushes), "
        "%d no_dg_event, %d no_matchup_data, %d no_player_match, %d errors",
        stats["markets_found"],
        stats["tournaments_grouped"],
        stats["tournaments_with_dg"],
        stats["api_calls"],
        stats["outcomes_resolved"],
        stats["winners_set"],
        stats["losers_set"],
        stats["pushes"],
        stats["no_dg_event"],
        stats["no_matchup_data"],
        stats["no_player_match"],
        len(stats["errors"]),
    )
    return stats


_OUTCOME_PREFETCH_BLOCK = 2000


async def _prefetch_outcomes(session, market_ids):
    """Load ``(id, name)`` for a BLOCK of markets in ONE round trip.

    LAT-P154: the two game-score resolvers used to issue
    ``SELECT id, name FROM futures_outcomes WHERE market_id = :mid`` once per
    candidate market. Measured on production 2026-08-30 that statement costs
    1.114 ms; the shared candidate scan returns **91,776** markets, so the
    spread/total resolver alone spent ~102 s per cycle inside that loop — a
    quarter of the whole `score_resolution` phase (397.0 s of a 553.6 s
    pipeline), which is why `backfill_winners` never reached its calibration
    half. Fetching a block at a time turns 91,776 round trips into ~46.

    Returns ``{market_id: [row, ...]}`` with each market's outcomes ordered by
    id. The moneyline resolver already ordered by id; the spread/total resolver
    left the order to the index scan, so this also makes that order
    deterministic (it was already id-ordered in practice — the plan's index is
    ``ix_futures_outcomes_market_id``, whose heap order tracks insertion).
    """
    by_market: dict = {}
    ids = list(market_ids)
    if not ids:
        return by_market
    result = await session.execute(
        text("""
            SELECT market_id, id, name FROM futures_outcomes
            WHERE market_id = ANY(:ids) ORDER BY market_id, id
        """),
        {"ids": ids},
    )
    for row in result.all():
        by_market.setdefault(row.market_id, []).append(row)
    return by_market


#: A Kalshi series whose question is bounded to ONE PERIOD of a game, so the
#: FINAL score cannot answer it (#4923).
#:
#: Matched against the SERIES — the part of the ticker before the first dash —
#: because the suffix is a date and two club codes, and 282 event-linked
#: markets carry an accidental "1h" there: `KXWTAMATCH-26JUL11HODCHA` is Hodzic
#: vs Chan on the 11th, not a first half. The old `"1h" in ticker_lower` read
#: the whole ticker and called all 282 first-half markets.
#:
#: The alternatives are the four period grammars measured over all 899
#: event-linked Kalshi series on production 2026-09-10: halves (`KXEPL1H`,
#: `KXMLS1HBTTS`, `KXNFL2HSPREAD`, `KXNCAAMB1HWINNER`), quarters
#: (`KXNBA1QWINNER`, `KXNFL2QBTTS`, `KXNCAAF4QSPREAD`), the MLB first-N-innings
#: windows (`KXMLBF5`, `KXMLBF5TOTAL`, `KXMLBF3`, `KXMLBF7`) and the
#: first-inning run (`KXMLBRFI`).
#:
#: `[1-4]h` REFUSES A PRECEDING `h`, and that lookbehind is the whole reason
#: this is a regex and not a tuple of substrings: `KXEPLH2H` and
#: `KXEPLH2HFINISH` are head-to-head markets about the WHOLE game. They are the
#: only false positive in the 899, and a false positive here does not print a
#: wrong verdict — it silently deletes a correct one, which is the harder bug
#: to ever notice.
#:
#: The MLB first-N-innings alternative is anchored to the END of the series
#: (`f[357]` + an optional `spread`/`total`) because `f5` is otherwise a
#: substring of college-football families: `KXNCAAF3QSPREAD` is NCAAF's third
#: quarter, and it is refused by the `[1-4]q` alternative on its own terms.
#:
#: Deliberately NOT here: maps (`KXCS2MAP`), tennis sets (`KXATPSETWINNER`) and
#: fight rounds (`KXUFCVICROUND`). None of them can reach either caller — the
#: candidate scan's own ticker regex admits neither — and a token that guards
#: nothing is a token nobody can test.
#:
#: NOT the same thing as ``_PERIOD_TICKER_PATTERN`` below, and neither replaces
#: the other. That one is anchored to `…SPREAD`, guards the NHL spread-inversion
#: rail, and is interpolated into SQL — so it must stay a Postgres ARE, which
#: has no lookbehind and therefore cannot express the `h2h` carve-out at all.
#: Widening it would silently change which rows that rail re-grades.
_PERIOD_SERIES_RE = re.compile(r"(?<!h)[1-4]h|[1-4]q|f[357](?:spread|total)?$|rfi$")


def _ticker_period(ticker: str | None) -> str | None:
    """The period a Kalshi ticker binds its question to; ``None`` = whole game.

    Returns the matched token (``"1h"``, ``"2q"``, ``"f5"``…) so a caller can
    both refuse a period it has no score for AND keep the one path that DOES
    have a score — first halves, which `_get_halftime_score` reconstructs.

    ONE CLASSIFIER, TWO CALLERS. `_resolve_kalshi_from_scores` and
    `_resolve_kalshi_spread_total_from_scores` both grade from the final score
    and both used to decide "is this a period market?" their own way: an
    explicit `_non_ml` ticker list in one (which named `1hwinner`/`2hwinner`
    and never learned `1qwinner`), a bare `"1h" in ticker_lower` in the other
    (which never learned `2h` at all). Two readings of one question is how
    #4923 got two different wrong answers.
    """
    series = (ticker or "").split("-", 1)[0].lower()
    match = _PERIOD_SERIES_RE.search(series)
    return match.group(0) if match else None


#: The same question asked of a market's NAME, for the venue that has no ticker
#: to ask it of (#6619).
#:
#: Polymarket's `external_id` is a bare integer — `'977353'` — so
#: `_ticker_period` reads a series with no period token in it, answers `None`,
#: and every caller below proceeds as though the market asked about the WHOLE
#: GAME. The segment marker for those rows lives in `futures_markets.name`
#: ("Deportivo Alavés vs. Valencia CF - Halftime Result"), which no classifier
#: read. Measured 2026-09-16: 203 Polymarket half markets already carry a
#: PERMANENT `game_score` verdict decided from the full-time score, on events
#: holding zero `scoring_plays` and no period linescore — i.e. the refusal
#: `_period_scores` exists to perform was never reached.
#:
#: Tight on purpose, and measured against every name in the table that contains
#: the word "half": `Halfpipe`, `Half-Life`, `Top Half`/`Bottom Half` (World Cup
#: bracket sides), `EPL Top Half Finishers` and `halfway-house` are the complete
#: set of non-segment uses (19 markets), and none of them matches. `half` alone
#: would have swept all 19 in.
_NAME_PERIOD_RE = re.compile(
    r"\b(?:(?P<h1>half[ -]?time|(?:1st|first)\s+half)"
    r"|(?P<h2>(?:2nd|second)\s+half))\b",
    re.IGNORECASE,
)


def _name_period(name: str | None) -> str | None:
    """``"1h"``/``"2h"`` when a market's NAME binds it to a half; else ``None``."""
    match = _NAME_PERIOD_RE.search(name or "")
    if match is None:
        return None
    return "1h" if match.group("h1") else "2h"


def _market_period(ticker: str | None, name: str | None) -> str | None:
    """The period this market's question is about, from whichever field says so.

    ONE CLASSIFIER, TWO CALLERS — `_ticker_period`'s rule, extended to the field
    the second venue writes the answer in. The ticker is consulted FIRST and
    wins: it is the more precise signal, it is the one `_PERIOD_SERIES_RE` was
    measured against, and deferring to it keeps this a pure no-op for every
    Kalshi market that already classified.

    So the only rows whose behaviour changes are ones a period token could not
    reach — and each of those is, today, being graded against a score that
    cannot answer its question. Nothing correct is withdrawn: the failure mode
    of this change is "still no verdict" (`_period_scores` refuses a half it
    cannot rebuild), never "a wrong one". That is #5052's argument and #4923's
    rule, applied to the arm #4923 could not see.
    """
    return _ticker_period(ticker) or _name_period(name)


#: The periods `_period_scores` can actually rebuild a score for. Everything
#: else stays REFUSED — #4923's rule that a wrong verdict is replaced by no
#: verdict first, and the refusal stays counted as `refused_period`.
#:
#: #5052: `2h` joins `1h` here. Quarters (`1q`–`4q`) and the MLB first-N
#: windows (`f3`/`f5`/`f7`) are deliberately NOT in this set — 91 + 69 markets
#: at the time of writing, and neither has a reconstructor. Adding a token here
#: without teaching `_period_scores` to rebuild it would grade it against the
#: FULL-GAME score, which is precisely #4923.
_RECONSTRUCTABLE_PERIODS = frozenset({"1h", "2h"})


#: #5214: WHICH KALSHI FAMILIES `_resolve_kalshi_from_scores` MAY GRADE AT ALL.
#:
#: That function knows one fact — the final score — so it may only answer the
#: three questions a final score decides: who won (`*GAME`, `*MATCH`) and did
#: both teams score (`*BTTS`). It used to decide this with `_non_ml`, a DENYLIST
#: of leg-type substrings, and a denylist answers the wrong question: it asks
#: "have I been told to stay away from this?" when the only safe question is
#: "can I actually grade this?". Anything nobody had thought to list was graded
#: as a moneyline.
#:
#: What that cost, measured on production 2026-09-11 ~14:0xZ:
#:   * REALIZED — 137 outcomes carry a verdict nothing could have computed:
#:     `KXNCAAMBFIRST10` 83 (who reaches 10 points first, graded as the game
#:     winner — Wisconsin 82-83 High Point, a ONE-POINT game, "High Point");
#:     `KXWTASETWINNER` 48 + `KXATPSETWINNER` 4; `KXUCLADVANCE` 2 (a two-leg
#:     tie graded off one leg). The set markets are self-refuting on our own
#:     rows: `…-26AUG21BEJKEY-1` and `-2` are Set 1 and Set 2 of a match that
#:     finished 2-1, both graded to the match winner, so one of the pair is
#:     necessarily wrong; `KXATPSETWINNER-26AUG30SWEMOU-3` grades a Set 3 that
#:     was never played (the match ended 2-0).
#:   * PENDING — 211 markets sit in the candidate scan RIGHT NOW that the
#:     denylist admits and this allowlist refuses: `KXNBA3D` 173 ("Triple
#:     Doubles"), `KXUFCROUNDS` 20 ("Round of Finish"), `KXNBA2D` 9, `KXMLBOUTS`
#:     7, `KXNFLPASSTDS` 1, `KXNFLRECYDS` 1.
#:   * LATENT — 141 of the 434 Kalshi families over completed events reach the
#:     moneyline branch, ~110 of them props (`KXNHLGOAL`, `KXNFLPASSYDS`,
#:     `KXUFCVICROUND`, `KXMLBRBI`…). They hold no `game_score` row only because
#:     Kalshi settled them first; gotcha #35 says that cover expires at 74-86
#:     days. No denylist could have enumerated them, which is the whole argument
#:     for inverting the rule.
#:
#: A refusal costs nothing a wrong verdict does not cost more: `game_score` is
#: not in OVERWRITABLE_WINNER_SOURCES_SQL, so a wrong one is PERMANENT, while an
#: ungraded row stays in the scan for the venue's own settlement and renders
#: honestly everywhere (#1638 / `_settled_grade_fields`).
#:
#: Keyed on the family — the segment before the first `-` — for #5116's reason:
#: the EVENT segment concatenates team abbreviations and makes short tokens
#: collide across the team boundary. `_ticker_period` already keys on the same
#: segment, so this is the established anchor in this file, not a new idea.
#:
#: `EXACTMATCH` is carved out BY NAME because it is the one family that ends in
#: an admitted suffix without asking an admitted question: `KXATPEXACTMATCH` /
#: `KXWTAEXACTMATCH` ask the exact set score ("Nuno Borges wins 2-0"). Those
#: markets carry 4-6 outcomes today, so `n_outcomes != 2` would also turn them
#: away — but that is an unrelated short-circuit, and a guard that only holds
#: because something else declines first is a guard that is not being tested.
#:
#: KNOWN RESIDUAL, deliberately not fixed here: a cricket test match can be
#: DRAWN with unequal run totals, so `KXWTESTMATCH` is admitted by the suffix
#: while `home_score <> away_score` does not mean somebody won. One market,
#: zero `game_score` rows.
_SCORE_GRADEABLE_FAMILY_RE = re.compile(r"(?:game|match|btts)$", re.IGNORECASE)
_SCORE_UNGRADEABLE_FAMILY_RE = re.compile(r"exactmatch$", re.IGNORECASE)

#: CERT-2624's repair. A suffix rule spells the question, but three sports write
#: the SAME question — "who won this contest?" — with a family that ends in
#: neither `game` nor `match`, so the regex above admitted `KXATPMATCH` and
#: refused `KXATPDOUBLES` for no reason a reader could defend.
#:
#: This file is not the first place that had to enumerate them.
#: `feeds_win_prob_blend` already decides which Kalshi tickers are canonical
#: WINNER lines — the ones whose YES price may write into the event's win-prob
#: blend — and it answers with exactly these two frozensets. Two functions asking
#: "is this the contest winner?" must never be able to disagree, so this one
#: READS THE SAME CONSTANTS rather than restating them. A family added to the
#: blend's vocabulary is admitted here in the same commit, by construction; a
#: hand-copied list is a second vocabulary that drifts on the first addition.
#: (The cert named four families. The constants hold six the suffix rule misses:
#: it omitted the two CHALLENGER doubles variants, which is the drift, arriving
#: before the list was even written down.)
#:
#: Admitting them is measured-safe, production 2026-09-11 ~15:0xZ:
#:   * COMBAT — `KXUFCFIGHT` has 416 linked markets, and the 50 whose event
#:     carries a score encode it as a pure winner flag: every one of the 50 is
#:     `1-0` or `0-1`, never a tie, never a judge's card. "Higher score wins" is
#:     therefore exactly right for a bout (spot-checked against the real results:
#:     Song Yadong `0-1` over Umar Nurmagomedov, Dolidze `1-0` over de Ridder).
#:   * DOUBLES — `KXATPDOUBLES` has 311 linked markets and **0** whose event
#:     carries a score, so admitting it is inert today; it is admitted for the
#:     same reason singles is, and grades the same way (sets won) if a score
#:     ever lands.
#:   * NOTHING IS BEING REPAIRED RETROACTIVELY. `game_score` outcomes across
#:     these families: `KXUFCFIGHT` 0/864, `KXBOXING` 0/618, `KXATPDOUBLES`
#:     0/623 — and the control that makes those zeros mean something is
#:     `KXATPMATCH`, a family this rule has ADMITTED all along, also 0/5185.
#:     The venue settles these itself (802, 602, 609 and 5177 by `api_settlement`
#:     and friends), so the score path is a fallback that has never fired here.
#:     The exposure is the ~100 rows the venue has NOT settled, against gotcha
#:     #35's 74-86 day purge — which is precisely the cert's point, and why the
#:     repair is worth making even though nothing changes today.
#:
#: #2460 added a third frozenset to that vocabulary (cricket and darts). It is
#: read here too, for the reason above; every member ends in `match`, so the
#: suffix rule already graded them and this changes no verdict.
_CANONICAL_WINNER_FAMILIES = frozenset(
    COMBAT_FIGHT_WINNER_PREFIXES | TENNIS_MATCH_WINNER_PREFIXES
    | OTHER_MATCH_WINNER_PREFIXES
)


def _score_gradeable_family(ticker: str | None) -> bool:
    """Can `_resolve_kalshi_from_scores` grade this ticker's family at all?

    True only for full-game winner and both-teams-to-score families. See
    `_SCORE_GRADEABLE_FAMILY_RE` for the measured population and why this is an
    allowlist rather than another entry on `_non_ml`, and
    `_CANONICAL_WINNER_FAMILIES` for the fight/doubles winner lines that ask the
    same question without the suffix that spells it.
    """
    family = (ticker or "").split("-", 1)[0]
    # The refusal is consulted first and wins: `EXACTMATCH` is not a winner line
    # whatever else matches, and a carve-out that a later arm could overturn is
    # not a carve-out.
    if _SCORE_UNGRADEABLE_FAMILY_RE.search(family):
        return False
    if family.lower() in _CANONICAL_WINNER_FAMILIES:
        return True
    return _SCORE_GRADEABLE_FAMILY_RE.search(family) is not None


async def _period_scores(
    session,
    event_id: int,
    period: str | None,
    final_home: int | None,
    final_away: int | None,
) -> tuple[int, int] | None:
    """The ``(home, away)`` score for the segment a period ticker asks about.

    ``None`` period = the whole game, so the final score is the answer.
    ``None`` RETURN = the segment cannot be rebuilt and the caller must refuse
    — never fall back to the full-game score, which is the #4923 defect.

    #5052. The refusing loop in `_resolve_kalshi_spread_total_from_scores` was
    turning away 356 settled 2H markets / 1,401 outcomes whose arithmetic was
    already in this module, 1,800 lines below it. This is that arithmetic,
    hoisted to one place so both readings cannot drift apart again — the same
    ONE CLASSIFIER, TWO CALLERS argument `_ticker_period` makes.

    2H IS FINAL MINUS HALFTIME, **overtime included**. That is not an oversight
    and it is not a free choice: `_resolve_kalshi_period_props` already grades
    2H exactly this way, so any other reading here would make two loops in one
    file disagree about what "2H" means for the same game. If Kalshi's own 2H
    rules are ever measured to exclude OT, both sites move together.
    """
    if period is None:
        if final_home is None or final_away is None:
            return None
        return (final_home, final_away)

    h1 = await _get_halftime_score(session, event_id)
    if h1 is None:
        return None

    if period == "1h":
        return (h1[0], h1[1])

    if period == "2h":
        # A first half we cannot subtract FROM is as unusable as one we cannot
        # reconstruct. The candidate scan already requires both final scores,
        # so this is a guard against a caller that does not, not dead code.
        if final_home is None or final_away is None:
            return None
        return (final_home - h1[0], final_away - h1[1])

    return None


async def _resolve_kalshi_from_scores(scan_out: dict | None = None):
    """Resolve Kalshi game markets from actual Event scores.

    For Kalshi markets linked to Events (via event_id) where the Kalshi
    API has purged the settlement data, uses the game score to determine
    winners. Handles:
    - Moneyline (2 outcomes per team): match outcome name to home/away
    - BTTS (ticker contains 'btts'): both scores > 0
    - Single-outcome moneyline ("Yes"): use ticker team abbreviation

    ``scan_out`` (LAT-P154): an optional dict the caller supplies to receive
    this run's candidate scan so `_resolve_kalshi_spread_total_from_scores`
    can reuse it instead of re-running the identical 46 s statement. It is
    populated with ``{"candidates": rows, "locked_market_ids": set}`` — see
    that function's ``scan_in`` for why the locked set is the exact stand-in
    for re-running the HAVING clause after this function's commits.
    """
    stats = {"moneyline": 0, "btts": 0, "skipped": 0, "refused_period": 0,
             "refused_family": 0,
             # #8132: a leg this crowner declined to overwrite because a higher
             # authority already graded it. A refusal that is not counted is a
             # refusal nobody finds — and this one is the difference between
             # "the guard held" and "nothing reached these rows".
             "protected_legs_refused": 0,
             "errors": []}
    # Markets this run has just given a non-overwritable winner. A market only
    # leaves the shared candidate set when SOME outcome ends up
    # `is_winner AND resolution_source NOT IN (overwritable)` — and every write
    # below stamps 'game_score', which is not overwritable. So "wrote a True"
    # is exactly the HAVING clause's exclusion, and nothing else is.
    locked_market_ids: set = set()

    try:
        async with get_task_session() as session:
            result = await session.execute(text("""
                    SELECT fm.id AS market_id, fm.name AS market_name,
                           fm.external_id AS ticker,
                           e.id AS event_id,
                           e.home_team_name, e.away_team_name,
                           e.home_score, e.away_score,
                           COUNT(fo.id) AS n_outcomes
                    FROM futures_markets fm
                    JOIN events e ON e.id = fm.event_id
                    JOIN futures_outcomes fo ON fo.market_id = fm.id
                    WHERE fm.status = 'resolved'
                      AND e.status IN ('completed', 'closed')
                      AND e.home_score IS NOT NULL
                      AND e.away_score IS NOT NULL
                      AND fo.current_probability IS NOT NULL
                    GROUP BY fm.id, fm.name, fm.external_id, e.id,
                             e.home_team_name, e.away_team_name,
                             e.home_score, e.away_score
                    HAVING SUM(CASE WHEN fo.is_winner
                               AND fo.resolution_source NOT IN
                                   """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                               THEN 1 ELSE 0 END) = 0
                    LIMIT 100000
                """))
            markets = result.all()
            if scan_out is not None:
                scan_out["candidates"] = markets

            # Commit incrementally so a long run drains the full backlog (was
            # starved by a 10K row cap vs ~41K selectable, #907) and partial
            # progress survives a timeout/error instead of rolling back the
            # whole batch (gotcha #6). Check is at the top of the loop so the
            # body's many `continue` paths can't skip it.
            block_outcomes: dict = {}
            for i, row in enumerate(markets):
                if i and i % 500 == 0:
                    await session.commit()
                if i % _OUTCOME_PREFETCH_BLOCK == 0:
                    # LAT-P154: one round trip per block instead of one per
                    # market. Bounded memory: a block is 2,000 markets.
                    block_outcomes = await _prefetch_outcomes(
                        session,
                        [m.market_id for m in
                         markets[i:i + _OUTCOME_PREFETCH_BLOCK]],
                    )
                ticker_lower = (row.ticker or "").lower()

                # THIS FUNCTION GRADES FROM THE FINAL SCORE, SO IT MAY ONLY
                # ANSWER QUESTIONS ABOUT THE FINAL SCORE (#4923).
                #
                # The `_non_ml` ticker list below is the same rule written out
                # by hand, and it aged the way hand-written lists do: it names
                # `1hwinner`/`2hwinner`/`1htotal`, and it is reached by NEITHER
                # of the two branches that were caught inventing verdicts.
                #
                #   * BTTS `continue`s ~40 lines above it. `KXMLS1HBTTS-…`
                #     contains `btts`, so a FIRST-HALF question was answered
                #     with "did both teams score in the WHOLE match" — 49
                #     markets, 45 of them affirmative. On production,
                #     `/futures/60489789` told a reader **"Yes ✅ WON — markets
                #     gave this just 1%"** about a first half that finished
                #     1–0. Kalshi's own grade of the sibling market on the same
                #     event (`1st Half Correct Score` → `Chicago Fire wins 1H
                #     1-0`, `api_settlement`) is what proves it false.
                #   * Quarter winners were never in the list at all
                #     (`KXNBA1QWINNER`), so a 2-outcome quarter market took the
                #     moneyline path on the game's final margin.
                #
                # A refusal here is not a lost verdict. `game_score` is not in
                # OVERWRITABLE_WINNER_SOURCES_SQL, so a wrong one is PERMANENT —
                # the candidate scan drops any market already holding one, and
                # no later authority can repair it. Leaving the row ungraded
                # keeps it in the scan for the venue's own settlement, and an
                # ungraded row is a state every surface already renders
                # honestly (#1638 / `_settled_grade_fields`).
                if _market_period(row.ticker, row.market_name) is not None:
                    stats["refused_period"] += 1
                    continue

                # #5214: and it may only answer questions a final score DECIDES.
                # The period refusal above catches "the right question about the
                # wrong window"; this catches "a question the final score cannot
                # answer at all" — who reached 10 points first, who won set 2,
                # who advances on aggregate, how many triple-doubles. Read
                # `_SCORE_GRADEABLE_FAMILY_RE` for the measured population; the
                # short version is that `_non_ml` below is a denylist and could
                # never have enumerated the ~110 prop families that reach here.
                if not _score_gradeable_family(row.ticker):
                    stats["refused_family"] += 1
                    continue

                # BTTS: both teams to score
                if "btts" in ticker_lower:
                    btts_yes = row.home_score > 0 and row.away_score > 0
                    # The one market-WIDE game_score write in this module, so the
                    # guard's granularity differs here and the counter says so:
                    # a board whose every leg is protected writes 0 rows and is
                    # counted as refused, while a partially-protected board
                    # writes its unprotected legs and counts as graded. Legs
                    # skipped inside a partial write are not individually
                    # counted — the alternative is a second round trip per BTTS
                    # market for a number nothing reads.
                    btts_write = await session.execute(
                        text("""
                            UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'game_score', last_updated = NOW()
                            WHERE market_id = :mid
                              AND COALESCE(resolution_source, '') NOT IN """ + _GAME_SCORE_LEG_GUARD_SQL + """
                        """),
                        {"won": btts_yes, "mid": row.market_id},
                    )
                    if btts_write.rowcount == 0:
                        stats["protected_legs_refused"] += 1
                        continue
                    if btts_yes:
                        locked_market_ids.add(row.market_id)
                    stats["btts"] += 1
                    continue

                # Skip non-moneyline market types — these are handled by
                # the spread/total/player prop resolvers. Half/period WINNER
                # markets (1hwinner/2hwinner) must be skipped too: this branch
                # resolves from FINAL game scores, but a half/period winner needs
                # the HALFTIME/period score (handled by the spread/total resolver's
                # team-name fallback via _get_halftime_score). Without this guard,
                # once box-score backfill populates final scores, a team that won
                # the game but lost the 1st half would be mis-resolved as the 1H
                # winner — corrupting calibration (#816, gotcha #21).
                _non_ml = (
                    "total",
                    "spread",
                    "pts",
                    "reb",
                    "ast",
                    "3pt",
                    "blk",
                    "stl",
                    "hrr",
                    "hit",
                    "tb",
                    "ks",
                    "hr",
                    "rfi",
                    "f5",
                    "mention",
                    "1htotal",
                    "1hspread",
                    "1hwinner",
                    "2htotal",
                    "2hspread",
                    "2hwinner",
                )
                if any(t in ticker_lower for t in _non_ml):
                    stats["skipped"] += 1
                    continue

                # Moneyline: need distinct scores (no ties)
                if row.home_score == row.away_score:
                    stats["skipped"] += 1
                    continue

                # Only handle 2-outcome markets (team vs team)
                if row.n_outcomes != 2:
                    stats["skipped"] += 1
                    continue

                home_won = row.home_score > row.away_score

                # LAT-P154: was one round trip per market
                # (`SELECT id, name FROM futures_outcomes WHERE market_id = :mid
                # ORDER BY id`); the block prefetch above returns exactly that,
                # id-ordered, for 2,000 markets at a time.
                outs = block_outcomes.get(row.market_id, [])
                if len(outs) != 2:
                    stats["skipped"] += 1
                    continue

                home_tokens = (
                    set(row.home_team_name.lower().split())
                    if row.home_team_name
                    else set()
                )
                away_tokens = (
                    set(row.away_team_name.lower().split())
                    if row.away_team_name
                    else set()
                )

                resolved_any = False
                for out in outs:
                    name_lower = (out.name or "").lower()
                    name_tokens = set(name_lower.split())

                    # #6590: a draw leg is not a team, and its name may embed
                    # both clubs — the token test below would side it.
                    draw_verdict = _draw_leg_verdict(out.name)
                    if draw_verdict == "refuse":
                        continue
                    if draw_verdict is False:
                        # This branch only runs on a non-level score, which
                        # decides a bare draw.
                        won = False
                    else:
                        is_home = bool(home_tokens & name_tokens)
                        is_away = bool(away_tokens & name_tokens)

                        if is_home and not is_away:
                            won = home_won
                        elif is_away and not is_home:
                            won = not home_won
                        else:
                            continue

                    ml_write = await session.execute(
                        text(
                            "UPDATE futures_outcomes SET is_winner = :won, resolution_source = :src, last_updated = NOW() WHERE id = :oid AND COALESCE(resolution_source, '') NOT IN " + _GAME_SCORE_LEG_GUARD_SQL
                        ),
                        {"won": won, "oid": out.id, "src": "game_score"},
                    )
                    if ml_write.rowcount == 0:
                        # The leg already carries a grade this crowner may not
                        # supersede. Counted, never silent — and NOT counted as a
                        # moneyline resolution, which would report a verdict that
                        # was refused.
                        stats["protected_legs_refused"] += 1
                        continue
                    resolved_any = True
                    if won:
                        locked_market_ids.add(row.market_id)

                if resolved_any:
                    stats["moneyline"] += 1
                else:
                    stats["skipped"] += 1

            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Kalshi score resolution error: %s", e)

    if scan_out is not None:
        scan_out["locked_market_ids"] = locked_market_ids

    total = stats["moneyline"] + stats["btts"]
    logger.info(
        "Kalshi score resolution: %d moneyline, %d btts, %d skipped, "
        "%d refused_period, %d protected_legs_refused, %d errors",
        stats["moneyline"],
        stats["btts"],
        stats["skipped"],
        stats["refused_period"],
        stats["protected_legs_refused"],
        len(stats["errors"]),
    )
    return stats


#: A margin leg — "{team} wins [the 2H] by over|more than N points" — and the
#: two capture groups every consumer reads: (1) the team, (2) the line.
#:
#: CERT-2603 WIDENED IT, from "by over" with an optional `the 1H` infix to any
#: period infix and either phrasing. #5052 taught this module to rebuild a
#: second-half score, and a parser that cannot read the legs is a reconstructor
#: with nothing to grade: of the 4,410 2H spread legs on production it read
#: ZERO. The three shapes it now reads are the only three that exist, measured
#: 2026-09-11 by collapsing every digit in every 2H spread leg's name:
#:     1,968 legs / 246 mkts  "{team} wins the 2H by over N points"
#:     1,851 legs / 104 mkts  "{team} wins 2H by over N points"
#:       591 legs / 297 mkts  "{team} wins the 2H by more than N goals"
#:
#: THE PERIOD INFIX IS SAFE BECAUSE THE TICKER, NOT THE NAME, PICKS THE SCORE.
#: A period name graded against a full-game score is #4923 verbatim, so the
#: question was measured rather than reasoned about: across all 125,865 margin
#: legs on production, the period token in the NAME and the period token in the
#: TICKER agree in every single row (25,881 H/H · 10,564 Q/Q · 89,372 none/none
#: · 48 F5). There is no leg that says "2H" on a full-game ticker. Quarters and
#: F5 are read by this pattern and still never graded here — `_ticker_period`
#: sends them to `refused_period` above the spread branch, and the only other
#: caller (`_resolve_kalshi_period_props`) holds a real per-period score.
#:
#: "BY MORE THAN" IS THE SAME QUESTION AS "BY OVER", and that is measured too,
#: not assumed: graded against Kalshi's OWN `api_settlement` verdicts on the 304
#: full-game "by more than" legs that carry one, this parser plus
#: `_spread_outcome_is_winner` agrees on 302 (99.3%). Both disagreements are one
#: event (`KXCONMEBOLSUDSPREAD-26SEP10CIETOR`) whose stored home/away
#: orientation contradicts the venue's own grades — an event-graph defect that
#: hits the "by over" legs it already grades identically, filed separately.
#: That population is #4236's, and reading it here is what closes #4236's
#: grading half.
_SPREAD_RE = re.compile(
    r"(.+?) wins(?:\s+(?:the\s+)?[1-4]\s*(?:H|Q|HALF)\b)?"
    r" by (?:over|more than) (\d+\.?\d*)\s+(?:points|runs|goals)",
    re.IGNORECASE,
)

#: #5052: "this leg states a MARGIN THRESHOLD", deliberately WIDER than
#: `_SPREAD_RE` — it is the set of legs the team-name winner fallbacks and the
#: team-total grader must never touch, not the set anything can grade.
#:
#: WHY IT IS STILL NOT `_SPREAD_RE`, now that `_SPREAD_RE` reads every shape
#: production currently carries. The two patterns answer different questions.
#: `_SPREAD_RE` asks "can I grade this leg?"; this one asks "is this leg a
#: margin question at all?" — and the guard has to keep answering yes for the
#: phrasings the grader has NOT been taught, because those are exactly the legs
#: that would otherwise be answered by something that grades a different
#: question. A leg reading "wins the second half by more than 1.5 goals", or
#: any unit outside points/runs/goals, is unreadable today and must stay blank
#: rather than become a winner verdict.
#:
#: THE HAZARD IS NOT HYPOTHETICAL AND IT IS NOT ONLY THE WINNER FALLBACK.
#: An unreadable margin leg used to be harmless: it fell through to `no_parse`.
#: #5052 made it dangerous, because a 2H market that now reconstructs a score
#: reaches graders that answer "did this team win the segment" or "did this
#: team score over N" — neither of which is what the leg asks. On a half that
#: finished 1–0, "wins the 2H by more than 1.5 goals" is FALSE for both sides
#: while the winner fallback would write True for the winner. Measured on the
#: pre-repair branch, `_team_total_outcome_is_winner` did the same thing from
#: the other direction: it read "Chicago Bears wins the 2H by over 9.5 points"
#: as a TEAM called "Chicago Bears wins the 2H by" with a 9.5 line and returned
#: True on a 10–3 half whose real answer is False. `game_score` is not in
#: OVERWRITABLE_WINNER_SOURCES_SQL, so either verdict would be PERMANENT
#: (#4923, gotcha #21).
#:
#: Both doors are now shut structurally: `_SPREAD_RE` reads the 3,819 "by over"
#: 2H legs so they are graded on their own margin, and this pattern refuses the
#: residue at both graders. No reconstructor can turn a margin question into a
#: winner answer or a team-total answer.
_MARGIN_CLAIM_RE = re.compile(
    r"\bwins\b.*\bby (?:over|more than)\s+\d",
    re.IGNORECASE,
)

#: CERT-506: the SINGLE authority on "this Kalshi spread ticker is a PERIOD
#: market, not a full game". It exists because #2352's first attempt hand-wrote
#: the character class `[0-9](H|Q|HALF)SPREAD` in the SQL and a matching notion
#: in Python, and the pair silently omitted **F5** — Kalshi's MLB first-five-
#: innings family. That omission was not a typo, it was a duplicated definition:
#: this module ALREADY knows `kxmlbf5*` is period work (`_resolve_kalshi_period_
#: props` sets `period_key = "f5"` on exactly that prefix), and the widened rail
#: below did not consult it. So there is now one literal, and both the SQL
#: predicate and the Python guard are derived from it.
#:
#: `[0-9](H|Q|HALF)` covers 1H/2H/1Q-4Q/1HALF; `F5` covers `KXMLBF5SPREAD`. No
#: full-game family in production matches either — in particular
#: `KXLIGUE1SPREAD` has a digit immediately before SPREAD and is correctly KEPT,
#: which is why the digit is anchored to an H/Q/HALF that follows it.
_PERIOD_TICKER_PATTERN = r"([0-9](H|Q|HALF)|F5)SPREAD"
_PERIOD_TICKER_RE = re.compile(_PERIOD_TICKER_PATTERN, re.IGNORECASE)

#: #2352: does this spread outcome NAME describe a PERIOD rather than the full
#: game? Kalshi writes "Detroit wins the 1H by over 9.5 points",
#: "GB Packers wins 2H by over 9.5 points", "Spurs wins 2Q by over 3.5 points",
#: and — the shape CERT-506 caught — "Arizona -1.5 first 5 innings".
#: Only the `the 1H` form is matched by ``_SPREAD_RE`` today, and that is
#: deliberate: the MAIN resolver detects `1h` in the ticker and grades it against
#: a reconstructed halftime score.
#:
#: This is the SECOND filter, and it is deliberately independent of the ticker
#: one. A ticker pattern silently admits the next Kalshi period family the day it
#: appears; a name test does not. Verified against all 13 distinct period name
#: shapes in production plus the F5 wording.
_PERIOD_SPREAD_NAME_RE = re.compile(
    r"\bwins\s+(?:the\s+)?[1-4]\s*(?:H|Q|HALF)\b"
    r"|\bfirst\s+(?:5|five)\s+innings\b"
    r"|\bF5\b",
    re.IGNORECASE,
)
_TOTAL_RE = re.compile(
    r"^(?P<dir>Over|Under)\s+(\d+\.?\d*)\s+(?:1H\s+)?(?:2H\s+)?(?:team\s+)?(?:total\s+)?(?:points|runs|goals|maps|rounds|kills)(?:\s+scored)?$",
    re.IGNORECASE,
)
# CERT-495: the TEAM-total leg — "{Team} over N runs scored". Distinct from
# `_TOTAL_RE` (which is game total, home + away, and carries no team) and from
# `_SPREAD_RE` (margin, not raw score). The direction group mirrors `_TOTAL_RE`
# so the three graders read the same way.
_TEAM_TOTAL_RE = re.compile(
    r"(.+?)\s+(?P<dir>over|under)\s+(\d+\.?\d*)\s+(?:points|runs|goals)",
    re.IGNORECASE,
)

_FIRST_HALF_PERIODS = {
    "q1",
    "q2",
    "1q",
    "2q",
    "1st",
    "2nd",
    "1st half",
    "first half",
    "1h",
    "top 1st",
    "bot 1st",
    "top 2nd",
    "bot 2nd",
    "top 3rd",
    "bot 3rd",
    "top 4th",
    "bot 4th",
    "top 5th",
    "bot 5th",
    "1st period",
    "2nd period",
}


#: A leg that asks "did this segment end level?" rather than naming a team.
#: `\b` is load-bearing: real clubs `Tienen` and `Drawsko` must stay on the team
#: path, and no row in `teams` starts with either word (measured, #6590).
_DRAW_OUTCOME_RE = re.compile(r"^(?:draw|tie)\b", re.IGNORECASE)

#: ...and one that asks it about THE SAME segment, so a not-level segment
#: decides it. The optional parenthetical is the match name, not a qualifier
#: ("Draw (SK Beveren vs. Oud-Heverlee Leuven)").
_BARE_DRAW_OUTCOME_RE = re.compile(
    r"^(?:draw|tie)\s*(?:\([^)]*\))?$", re.IGNORECASE
)


def _draw_leg_verdict(name):
    """How a team-vs-team loop must treat one outcome: ``None``/``False``/skip.

    Returns ``None`` when the leg names a team and the caller's own token
    matching should proceed; ``False`` when the leg is a draw the caller's
    segment has already decided; and the string ``"refuse"`` when it is a draw
    about SOME OTHER segment, which the caller may neither grade nor side.

    ── WHY THE TEAM LOOPS NEEDED THIS (#6590) ───────────────────────────────

    Both 2-outcome loops decide a leg by intersecting whitespace tokens of its
    name with the home/away team names, on the assumption that BOTH legs name a
    team. A draw leg breaks the assumption, and a draw leg that embeds the two
    club names breaks it silently, because `.split()` leaves punctuation
    attached::

        home="SK Beveren" -> {sk, beveren};  away="Leuven" -> {leuven}
        "Draw (SK Beveren vs. Oud-Heverlee Leuven)"
            home hit = {beveren}   away hit = {}   <-- "leuven)" != "leuven"
            is_home=True -> won = home_won = True

    So production served **two winners on one mutually-exclusive market**:
    `/futures/60015154` printed "Settled — SK Beveren won." above a Final
    Results card badging BOTH `SK Beveren` and `Draw (…)` as `Won · 100%
    Settled`, on a match that finished 3–0. `game_score` is not in
    ``OVERWRITABLE_WINNER_SOURCES_SQL``, so such a row is PERMANENT.

    A bare draw is graded rather than refused because both callers already
    guarantee the segment is not level, which DECIDES it — and the honest
    ``False`` reads better than a withheld row. A qualified draw is refused for
    the #4923 reason: `tie 1st half`, `draw 2-2`, `draw 1h 1-1`,
    `tie 9th inning` and `draw/no contest` are all real measured shapes that
    ask about a different segment than the one the caller holds a score for,
    and a final score may not answer them.
    """
    if not _DRAW_OUTCOME_RE.match(name or ""):
        return None
    return False if _BARE_DRAW_OUTCOME_RE.match(name or "") else "refuse"


def _decide_three_way_winner(outcome_names, home_team_name, away_team_name,
                             h_score, a_score):
    """Decide is_winner per outcome for a 3-outcome Team/Team/Tie winner market.

    Used for markets like KXNCAAMB1HWINNER which carry three outcomes
    (Home team / Away team / Tie); the 2-outcome team-name fallback skips them.

    h_score/a_score are home/away scores (half-time scores for 1H markets).
    Returns a {index: bool} map aligned to ``outcome_names`` order, or ``None``
    when the outcomes are not a clean Team/Team/Tie triple or scores are missing.
    """
    if len(outcome_names) != 3 or h_score is None or a_score is None:
        return None
    home_tokens = set((home_team_name or "").lower().split())
    away_tokens = set((away_team_name or "").lower().split())
    kinds = []
    for nm in outcome_names:
        n = (nm or "").lower().strip()
        toks = set(n.split())
        is_home = bool(toks & home_tokens) and not bool(toks & away_tokens)
        is_away = bool(toks & away_tokens) and not bool(toks & home_tokens)
        if is_home and not is_away:
            kinds.append("home")
        elif is_away and not is_home:
            kinds.append("away")
        elif n in ("tie", "draw"):
            kinds.append("tie")
        else:
            return None
    if set(kinds) != {"home", "away", "tie"}:
        return None
    if h_score > a_score:
        winner = "home"
    elif a_score > h_score:
        winner = "away"
    else:
        winner = "tie"
    return {i: (kinds[i] == winner) for i in range(3)}


def _spread_outcome_is_winner(
    outcome_name, home_team_name, away_team_name, home_score, away_score
):
    """#939: grade ONE "{team} wins by over N" spread outcome independently.

    NHL/NBA spread markets carry several such outcomes (home@1.5, home@2.5,
    away@1.5, away@2.5) that are NOT a complementary Yes/No pair (gotchas #17,
    #23). Each wins iff its OWN named team's actual margin exceeds its OWN line.
    A loss yields a negative margin, which never exceeds a positive line, so
    ``margin > line`` correctly encodes "named team won AND covered".

    Returns True/False, or None when the name isn't a spread outcome or the
    named team can't be matched to either side (caller should skip).

    #2352: side selection goes through ``_exclusive_team_side``, the same helper
    the team-total grader uses. This function used to pick with a bare token
    intersection, home first — so wherever the two clubs share a city, the city
    tokens alone satisfied the home branch and **every away leg was graded off
    the home margin**. ``New York M wins by over 1.5`` in Yankees(H) 6 – Mets(A) 2
    took the Yankees' +4. The class is catalogued in this repo as
    ``SHARED_CITY_DIFFERENT_CLUB`` (``tests/test_names_match_authority_2046.py``);
    it is not an edge case. Refusing an ambiguous leg is the designed outcome —
    ``is_winner`` here is Tier-1 ``game_score`` and gotcha #21 says an ungraded
    row beats a confidently wrong one.
    """
    sm = _SPREAD_RE.search(outcome_name or "")
    if not sm:
        return None
    if home_score is None or away_score is None:
        return None
    team_name = sm.group(1).strip()
    line = float(sm.group(2))
    # Normalize for matching: strips diacritics ("Montréal" -> "montreal") and
    # periods ("St. Louis" -> "st louis"). Without this, accented event names
    # never token-match the ASCII Kalshi outcome name and the outcome was left
    # at its old (inverted) value (#939: ~17 Montréal rows stayed wrong).
    from app.utils.name_normalization import normalize_team_name
    home_tokens = set(normalize_team_name(home_team_name or "").split())
    away_tokens = set(normalize_team_name(away_team_name or "").split())
    team_tokens = set(normalize_team_name(team_name).split())
    side = _exclusive_team_side(team_tokens, home_tokens, away_tokens)
    if side is None:
        return None
    margin = (
        home_score - away_score if side == "home" else away_score - home_score
    )
    return margin > line


#: #5055: the series the TOTAL re-grade rail (`_regrade_kalshi_total_inversions`)
#: is allowed to recompute, as a league alternation spliced into `^KX(...)TOTAL`.
#:
#: THE ANCHORING IS THE SAFETY PROPERTY, not a formatting choice. `TOTAL` binds
#: immediately after the league token, so `^KX(NCAAMB)TOTAL` matches
#: `KXNCAAMBTOTAL-…` and CANNOT match `KXNCAAMB1HTOTAL-…`. That refusal is
#: load-bearing: a first-half ladder's legs are named `Over 59.5 1H points
#: scored`, which `_TOTAL_RE` HAPPILY parses, and this rail only ever holds the
#: full-game score — so a period series in this list would grade every 1H leg
#: against the wrong quantity. Measured 2026-09-10: 6,881 graded 1H rungs on
#: `KXNCAAMB1HTOTAL` alone sit one careless `.*` away from exactly that.
#: A period series (`1H`/`2H`/`1Q`…`4Q`/`F5`) is NEVER added here; it needs a
#: period-score source, which is a different rail.
#:
#: Each league earned its place by measurement, not by looking similar to one
#: that did. Rate of stored-vs-recomputed disagreement, production, 2026-09-10:
#:   already in scope (the control): NBA 0.0% · MLB 0.2% · NHL 0.9%
#:   added here:                     NCAAMB 64.2% (3,917 of 6,098 rungs) ·
#:                                   BUNDESLIGA 55.7% · UCL 52.8% · UEL 51.6% ·
#:                                   ALEAGUE 47.8% · EPL 47.7% · LIGUE1 47.4% ·
#:                                   FACUP 45.0% · SERIEA 39.1% · BRASILEIRO
#:                                   38.5% · LALIGA 37.3% · FIFA 33.3% ·
#:                                   LIGAMX 31.6% · MLS 27.1% · NFL/NCAAF 0.0%
#: The residue is the old complementary-flip bug (#947): the pre-fix resolver
#: graded the first matching leg and flipped every sibling to `not won`, and
#: `game_score` is not in OVERWRITABLE_WINNER_SOURCES_SQL, so the fix could not
#: reach rows it had already written. 74% of the broken ladders still carry that
#: writer's fingerprint — exactly one leg dissenting from all the others.
_TOTAL_REGRADE_SCOPE_RE = (
    "^KX(NHL|NBA|MLB|NFL|NCAAF|NCAAMB|MLS|EPL|BUNDESLIGA|LALIGA|SERIEA"
    "|LIGUE1|UCL|UEL|LIGAMX|BRASILEIRO|ALEAGUE|FIFA|FACUP)TOTAL"
)


#: #5116: WHICH KALSHI MARKETS THE #755 MONEYLINE RE-NULL IS ALLOWED TO REACH.
#:
#: The re-null (`ml_repair`, two call sites) clears `is_winner`/`resolution_source`
#: on markets the moneyline resolver graded as game-winners when they are really
#: team totals, spreads or props, so the correct resolvers can re-grade them. It
#: identified them by matching a token list against the WHOLE `external_id`, and
#: seven of those tokens are two or three letters (`tb`, `ks`, `stl`, `ast`, `reb`,
#: `hit`, `f5`). A Kalshi ticker is `SERIES-EVENT[-STRIKE]`, and the EVENT segment
#: concatenates the two team abbreviations — so those tokens appeared by accident
#: ACROSS THE TEAM BOUNDARY in plain full-game markets: `KXMLBTOTAL-26APR171915
#: DE|TB|OS` (Detroit+Boston), `KXNHLTOTAL-26FEB25TOR|TB` (Tampa Bay),
#: `KXMLSTOTAL-26MAR01SD|STL`, `KXEPLTOTAL-26FEB21B|RE|BRI` (Brentford-Brighton
#: matching an NBA rebounds token). Those rows lost a CORRECT verdict every cycle.
#:
#: Measured on production 2026-09-11 12:4xZ over all 42,593 Kalshi `game_score`
#: outcomes: the old whole-id form matched 26,726; this form matches 26,054.
#: The 672-row difference is 16 families, ALL of them full-game — `*GAME`
#: (moneyline), `*TOTAL`, `*BTTS` — and a 40-row sample checked against the linked
#: event's final score was graded CORRECTLY in every case. Nothing is newly
#: matched (0 adds), so the change only stops damage.
#:
#: The market family is the segment BEFORE the first `-`, so that is where the
#: collision-prone short tokens are anchored. The long tokens stay unanchored
#: because at least one real family DOES carry its leg type after the dash —
#: `KXNCAAMBSGP-26APR04ILLCONNSPREAD` (same-game parlay) exists in
#: `futures_markets`. No such row is at `game_score` today, so both forms measure
#: identically (26,054 either way); the split costs nothing and keeps that family
#: reachable if the score resolver ever grades one.
#:
#: The union of the two lists is exactly the original twenty tokens — this is an
#: anchoring change, never a narrowing of intent. `test_ml_repair_anchoring_5116`
#: asserts that, and asserts the production false positives above stay unmatched.
#:
#: #5214 adds `first10|setwinner|advance`: the three families measured to be
#: holding a moneyline verdict they could never have earned (137 outcomes —
#: `KXNCAAMBFIRST10` 83, `KXWTASETWINNER` 48, `KXATPSETWINNER` 4, `KXUCLADVANCE`
#: 2). They are long and unambiguous, and anchoring them to the family segment
#: was checked against all 434 Kalshi families over completed events: they match
#: those three plus four other `*ADVANCE` families that hold no `game_score` row.
#:
#: THIS IS NOT THE ALLOWLIST, AND MUST NOT BECOME IT. `_score_gradeable_family`
#: admits only `*GAME`/`*MATCH`/`*BTTS`, because that is all ONE resolver can
#: grade. Driving this re-null from the same predicate would clear every
#: `*SPREAD`, `*TOTAL` and `*TEAMTOTAL` row as well — ~40,000 outcomes that
#: `_resolve_kalshi_spread_total_from_scores` grades correctly and owns. Two
#: different questions: "may the moneyline resolver touch this?" and "is this
#: verdict wrong?". Explicit tokens, one per measured family.
#:
#: The re-null and the allowlist ship together on purpose. Alone, the re-null is
#: #5116's loop in reverse — clear, re-grade, clear — and the reader sees a blank
#: only in the gap. With the allowlist refusing the family, the row is cleared
#: once and stays cleared, which is the acceptance criterion.
_ML_REPAIR_TOKENS_ANCHORED = (
    "(pts|reb|ast|3pt|blk|stl|hrr|hit|tb|ks|rfi|f5|first10|setwinner|advance)"
)
_ML_REPAIR_TOKENS_FREE = (
    "(teamtotal|spread|1hwinner|2hwinner|1htotal|2htotal|1hspread|mention)"
)
#: The predicate itself, so the two call sites cannot drift apart again.
_ML_REPAIR_NON_MONEYLINE_SQL = (
    "(fm.external_id ~* :ml_free_re"
    " OR split_part(fm.external_id, '-', 1) ~* :ml_anchored_re)"
)
_ML_REPAIR_PARAMS = {
    "ml_free_re": _ML_REPAIR_TOKENS_FREE,
    "ml_anchored_re": _ML_REPAIR_TOKENS_ANCHORED,
}


def _total_outcome_is_winner(outcome_name, home_score, away_score):
    """#945: grade ONE "Over/Under N ... scored" total outcome from the final score.

    total = home + away; "Over N" wins iff total > N, "Under N" iff total < N
    (gotcha #17: Kalshi threshold outcomes are OVER probabilities unless the name
    starts with "Under"/equals "No" — _TOTAL_RE captures the direction). Returns
    True/False, or None if the name isn't a total outcome or scores are missing
    (caller skips).
    """
    if home_score is None or away_score is None:
        return None
    tm = _TOTAL_RE.search(outcome_name or "")
    if not tm:
        return None
    direction = tm.group("dir").lower()
    line = float(tm.group(2))
    total = home_score + away_score
    return total > line if direction == "over" else total < line


#: CERT-499: the ONE provider nickname that production actually contains and that
#: no normalizer resolves. `normalize_team_name("A's")` is `"a's"` BY DESIGN — its
#: docstring says so, and it is shared with playoffs/march-madness/admin, so it is
#: not this resolver's to change. The event side spells the club `Athletics`.
#:
#: Deliberately NOT a general rule. Stripping the possessive to `a` and
#: prefix-matching would resolve `A's` against `Athletics` — and equally against
#: `Astros`, which is the opponent on 21 of the 56 production legs. There is no
#: rule that maps `A's` to one rather than the other; there is only the fact. So
#: this table is facts, sourced from the measured population (Athletics legs face
#: Houston 21, Philadelphia 14, Chicago White Sox 7, NY Mets 7, NY Yankees 7), and
#: anything not listed is REFUSED rather than guessed.
_PROVIDER_CLUB_ALIASES = {"a's": "athletics"}

#: Returned when a leg IS a team total but its club cannot be resolved. Distinct
#: from None ("not a team-total leg, not my business") because the caller must
#: treat the two differently — see the branch in
#: `_resolve_kalshi_spread_total_from_scores`.
_TEAM_TOTAL_UNRESOLVED = object()


def _exclusive_team_side(team_tokens, home_tokens, away_tokens):
    """Which side does ``team_tokens`` name — ``"home"``, ``"away"``, or None?

    CERT-498: a bare token intersection with home-first precedence silently
    hands every AWAY leg the HOME score whenever the two clubs share a city.
    ``New York M over 4.5`` in Yankees(H) 2 – Mets(A) 6 intersects
    ``{new, york}`` with the home tokens first, so it graded the Mets' ladder
    off the Yankees' score. The repository catalogues this class explicitly —
    ``SHARED_CITY_DIFFERENT_CLUB`` in ``tests/test_names_match_authority_2046.py``
    lists Mets/Yankees, Angels/Dodgers, Chargers/Rams, Clippers/Lakers,
    Islanders/Rangers — so it is a named identity class, not an edge case.

    The rule is EXCLUSIVITY. Tokens the two clubs share carry no information, so
    they are removed from both sides and from the claim; what is left is the
    discriminator. A side wins only if the discriminator matches it and NOT the
    other one. Anything else returns None and the caller skips the leg — an
    ungraded Tier-1 ``is_winner`` row is always safer than a confidently wrong
    one (gotcha #21).

    The prefix pass exists because Kalshi abbreviates the club, not the city:
    the production-derived fixture
    ``tests/fixtures/related_futures_15200831_identity_20260819.json`` carries
    ``Los Angeles D`` and ``Los Angeles A`` as literal outcome text. After the
    shared ``{los, angeles}`` is removed the discriminator is a single letter,
    which no exact token match can resolve, but ``"dodgers".startswith("d")``
    can — and only one side can win it. The pass is reached ONLY when the exact
    pass matched neither side, i.e. only where the old code already returned
    None, so it can add recall and cannot change an existing verdict.

    ``Chicago WS`` against White Sox / Cubs deliberately returns None: no
    remaining token starts with ``ws``. Refusing is the designed outcome.
    """
    team_tokens = {_PROVIDER_CLUB_ALIASES.get(t, t) for t in team_tokens}
    shared = home_tokens & away_tokens
    home_only = home_tokens - shared
    away_only = away_tokens - shared
    disc = team_tokens - shared
    if not disc:
        # The claim names nothing but the shared city ("New York over 4.5").
        return None

    def _pick(hit_home, hit_away):
        if hit_home == hit_away:
            return None
        return "home" if hit_home else "away"

    side = _pick(bool(disc & home_only), bool(disc & away_only))
    if side is not None:
        return side
    if disc & home_only or disc & away_only:
        # Named a token from BOTH clubs — genuinely ambiguous, do not guess.
        return None

    def _prefixes(side_tokens):
        return any(t and s.startswith(t) for t in disc for s in side_tokens)

    return _pick(_prefixes(home_only), _prefixes(away_only))


def _team_total_outcome_is_winner(
    outcome_name, home_team_name, away_team_name, home_score, away_score
):
    """CERT-495: grade ONE "{Team} over N runs scored" TEAM-total outcome alone.

    This is the third instance of one bug class in this module, and the first two
    are already fixed twelve hundred lines below: #939 (spreads) and #947 (totals)
    both used to grade the FIRST matching outcome and then flip every sibling to
    ``not won``, so a whole market landed all-True or all-False by insertion order.
    The team-total branch kept doing exactly that until now. The committed capture
    proves the shape is real and common: ``KXMLBTEAMTOTAL-26JUN052015CINSTL``
    (`docs/mockups/data/reds.json`) carries **fourteen** outcomes —

        St. Louis over 1.5 … 7.5 runs scored   (7 legs)
        Cincinnati over 1.5 … 7.5 runs scored  (7 legs)

    — every one of them an "over" leg. The old code derived a single boolean from
    whichever leg it happened to see first and wrote that boolean to all fourteen,
    so with St. Louis 5 – Cincinnati 3 it graded "Cincinnati over 7.5" a WINNER.
    LAT-P154's ``ORDER BY market_id, id`` on the shared prefetch did not create
    the defect, but it changed which leg comes first, which changes which way a
    market is corrupted — and it made the broken loop faster, which widens the
    reach. Order must not be able to matter at all, so it no longer can: each leg
    is graded on ITS OWN named team and ITS OWN line.

    A leg we cannot parse is returned as ``None`` and the caller SKIPS it. It is
    deliberately not assigned the complement of some other leg's verdict — that
    inference is the bug, not a fallback. ``is_winner`` is a Tier-1 column
    (gotcha #21); leaving a row alone is always safer than writing a value
    derived from a different question.

    Spread names are refused here rather than by the caller (#947: the greedy
    "(.+?) over N" also matches "Carolina wins by over 1.5 goals", which would
    grade a SPREAD by the team's raw score and shadow the correct spread branch).

    "Under" grades as ``score < line``, byte-for-byte the semantic
    :func:`_total_outcome_is_winner` uses for its own under leg — the three
    graders must not disagree about what "under" means. No live
    ``KXMLBTEAMTOTAL`` line in the capture is a whole number, so the push case
    this exposes is theoretical; when it does occur, both legs reading False is
    the truthful answer and matches the sibling.

    Returns True/False, or None when the name isn't a team-total leg, the named
    team matches neither side, or a score is missing (caller skips).
    """
    if home_score is None or away_score is None:
        return None
    if _SPREAD_RE.search(outcome_name or ""):
        return None
    # CERT-2603: the SAME refusal, for the margin legs `_SPREAD_RE` cannot read.
    # The line above was the whole defence and it is only as wide as the grader,
    # so a phrasing the grader has not been taught walked straight into
    # `_TEAM_TOTAL_RE` — whose `(.+?)` happily swallows the margin clause into
    # the TEAM name. Measured on the pre-repair branch: "Chicago Bears wins the
    # 2H by over 9.5 points" parsed as team "Chicago Bears wins the 2H by",
    # line 9.5, and returned True on a 10–3 half whose answer is False. 3,819
    # such legs became reachable the moment #5052 made 2H scores rebuildable.
    # Widening `_SPREAD_RE` closes those 3,819; this closes the class.
    if _MARGIN_CLAIM_RE.search(outcome_name or ""):
        return None
    tm = _TEAM_TOTAL_RE.match(outcome_name or "")
    if not tm:
        return None
    # Same normalization as `_spread_outcome_is_winner` — strips diacritics
    # ("Montréal" -> "montreal") and periods ("St. Louis" -> "st louis"). The
    # branch this replaces used a raw `.lower().split()`, which is the accented
    # -name miss #939 already paid for once.
    from app.utils.name_normalization import normalize_team_name

    side = _exclusive_team_side(
        set(normalize_team_name(tm.group(1).strip()).split()),
        set(normalize_team_name(home_team_name or "").split()),
        set(normalize_team_name(away_team_name or "").split()),
    )
    if side == "home":
        team_score = home_score
    elif side == "away":
        team_score = away_score
    # CERT-499: this leg IS a team total — the regex matched — and we could not
    # tell whose it is. Say so loudly instead of returning the same None that
    # means "not a team-total leg": a `game_score` winner is NOT in
    # OVERWRITABLE_WINNER_SOURCES_SQL, so grading the siblings and skipping this
    # one drops the market out of every future candidate scan and strands this
    # ladder permanently. All 56 production `A's` legs went this way.
    else:
        return _TEAM_TOTAL_UNRESOLVED
    line = float(tm.group(3))
    return (
        team_score > line
        if tm.group("dir").lower() == "over"
        else team_score < line
    )


# #140: Polymarket decomposes game totals into markets named "{A} vs. {B}: O/U N"
# whose two outcomes are literally "Over"/"Under" — the LINE lives in the MARKET
# name, not the outcome name (unlike Kalshi, so _TOTAL_RE above can't reach it).
# The strict "...: O/U N$" suffix isolates FULL-GAME team totals (total = home +
# away). Anything with a qualifier between the colon and "O/U" is deliberately
# NOT matched: "1H O/U" (halftime, needs reconstructed score), player props
# ("Points/Rebounds O/U"), tennis "Match/Set Games O/U" (games/sets, not our
# home+away score). The colon-immediately-before-O/U anchor is the discriminator
# (gotcha #21: never guess an ambiguous line/scope).
#
# #10590 — THE ANCHOR WAS HALF A DISCRIMINATOR. It refuses a qualifier AFTER the
# colon and says nothing about what stands BEFORE it, and Polymarket puts scope
# there too: "San Diego Padres Team Total: O/U 3.5", "Alabama Total Rushing
# Yards: O/U 125.5", "Bears Total Touchdowns: O/U 1.5", "Games Total: O/U 2.5",
# "T20 1st Innings 6 Overs Line: O/U 0.5". Every one of those matched the old
# `:\s*o/u\s*N$` and was graded against home + away — a 3–4 game recorded the
# Padres as over 4.5 runs, the venue's own Under at 0.9995 notwithstanding
# (3,624 team-total markets / 230 games on production, 2026-10-06). So the
# pattern now names the FULL-GAME shape positively: "{A} vs. {B}" before the
# colon, no second colon, and no "total" in the prefix (a team- or stat-total
# phrased with both sides is still not the game total). Anything else is
# refused, not guessed — the venue's own settlement grades it.
_POLY_TOTAL_MARKET_RE = re.compile(
    r"^(?P<prefix>[^:]+?\s+vs\.?\s+[^:]+?)\s*:\s*o/u\s*(?P<line>\d+\.?\d*)\s*$",
    re.IGNORECASE,
)
_POLY_TOTAL_SCOPED_PREFIX_RE = re.compile(r"\btotal\b", re.IGNORECASE)


def _poly_total_line(market_name):
    """#140: parse the O/U line from a Polymarket full-game total market name.

    Returns the line as a float for the strict "{A} vs. {B}: O/U N" full-game
    pattern, or None to skip (unparseable, or a scoped/prop/period/team total
    whose line or scope we must not guess — #10590).
    """
    m = _POLY_TOTAL_MARKET_RE.match((market_name or "").strip())
    if not m or _POLY_TOTAL_SCOPED_PREFIX_RE.search(m.group("prefix")):
        return None
    return float(m.group("line"))


async def _resolve_polymarket_total_from_scores(limit: int = 20000):
    """#140: grade ungraded Polymarket full-game Over/Under totals from scores.

    The ungraded cohort (ops OPS-475 census on #997: 18,985 resolved Polymarket
    markets with an Over/Under pair where NO side is is_winner=True) is #137's
    residual "resolution completeness" hypothesis — not model bias. 90% are
    game-linked with final scores already in our DB, so this resolution is
    deterministic and needs NO Gamma API: it is immune to the #985 rate-limit
    AND to Gamma's retention window (even aged>60d markets are saved because the
    score is local, not perishable).

    Grades ONLY the strict "{A} vs. {B}: O/U N" full-game pattern against the
    linked completed/closed event's total (home + away): "Over" wins iff
    total > line, "Under" iff total < line. total == line (a push, only possible
    on an integer line) and unparseable/scoped names are SKIPPED (gotcha #21).
    Writes is_winner + resolution_source='poly_total_score' via Core UPDATE,
    per-batch commits (#13) so partial progress survives a timeout (gotcha #6).
    Idempotent: once a side is set True the market's BOOL_OR excludes it next run.

    LAT-P154 — the name filter is now IN THE STATEMENT, and it is a correctness
    fix as much as a cost one. Measured on production 2026-08-30: the query
    returned its full ``LIMIT 20000`` and **all 20,000 rows failed
    ``_poly_total_line``**. Unparseable markets can never be graded, so they can
    never leave the ungraded set — they came back every 6-hour cycle, saturated
    the limit, and starved every genuinely gradable market behind them while
    costing 56 s of the 397 s `score_resolution` phase. The SQL predicate
    ``m.name ~* ':[[:space:]]*o/u'`` is strictly LOOSER than the Python regex
    (which is ``:\\s*o/u\\s*(\\d+\\.?\\d*)\\s*$`` — anything it matches contains
    the colon-o/u anchor), so it can only drop rows the loop below already
    skipped. The Python check stays as the authority; ``no_parse`` should now
    read ~0. It is served by the existing ``ix_futures_name_trgm`` GIN index —
    no DDL.

    #10590 tightened both halves together: the Python rule now requires the
    "{A} vs. {B}" full-game prefix, so the SQL predicate requires a
    whitespace-led ``vs`` before the colon
    (``'[[:space:]]vs[^:]*:[[:space:]]*o/u'``) — still LOOSER than the Python
    rule (it admits colons before the ``vs`` and a ``total`` in the prefix,
    which Python refuses), so the invariant above holds and the ~7,600
    esports "Games Total: O/U" and the team/stat totals stop cycling through
    the limit as ``no_parse``.
    """
    stats = {"graded": 0, "push_skip": 0, "no_parse": 0, "errors": []}
    try:
        async with get_task_session() as session:
            result = await session.execute(
                text("""
                    SELECT m.id AS market_id, m.name AS market_name,
                           e.home_score, e.away_score
                    FROM futures_markets m
                    JOIN events e ON e.id = m.event_id
                    JOIN futures_outcomes u ON u.market_id = m.id
                    WHERE m.source = 'polymarket'
                      AND m.status = 'resolved'
                      AND m.name ~* '[[:space:]]vs[^:]*:[[:space:]]*o/u'
                      AND e.status IN ('completed', 'closed')
                      AND e.home_score IS NOT NULL
                      AND e.away_score IS NOT NULL
                    GROUP BY m.id, m.name, e.home_score, e.away_score
                    HAVING BOOL_OR(u.is_winner) IS NOT TRUE
                       AND COUNT(*) FILTER (
                           WHERE u.name ILIKE 'over%' OR u.name ILIKE 'under%') > 0
                    LIMIT :lim
                """),
                {"lim": limit},
            )
            markets = result.all()

            for i, row in enumerate(markets):
                if i and i % 500 == 0:
                    await session.commit()
                line = _poly_total_line(row.market_name)
                if line is None:
                    stats["no_parse"] += 1
                    continue
                total = row.home_score + row.away_score
                if total == line:
                    # push — only possible on an integer line; never guess
                    stats["push_skip"] += 1
                    continue
                out = await session.execute(
                    text("SELECT id, name FROM futures_outcomes WHERE market_id = :mid"),
                    {"mid": row.market_id},
                )
                graded_any = False
                for oc in out.all():
                    nm = (oc.name or "").strip().lower()
                    if nm.startswith("over"):
                        won = total > line
                    elif nm.startswith("under"):
                        won = total < line
                    else:
                        continue
                    await session.execute(
                        text(
                            "UPDATE futures_outcomes SET is_winner = :won, "
                            "resolution_source = 'poly_total_score', "
                            "last_updated = NOW() WHERE id = :oid"
                        ),
                        {"won": won, "oid": oc.id},
                    )
                    graded_any = True
                if graded_any:
                    stats["graded"] += 1
            await session.commit()
        logger.info(
            "Polymarket total score resolution (#140): graded %d markets, "
            "%d push-skip, %d no-parse",
            stats["graded"],
            stats["push_skip"],
            stats["no_parse"],
        )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Polymarket total score resolution error: %s", e)
    return stats


async def _resolve_kalshi_spread_total_from_scores(scan_in: dict | None = None):
    """Resolve Kalshi spread and total markets from actual game scores.

    Handles both full-game and 1H markets:
    - Full-game spreads: "{team} wins by over N points" → check final margin
    - Full-game totals: "Over N points scored" → check final total
    - 1H spreads: "{team} wins the 1H by over N points" → reconstruct
      halftime score from scoring_plays
    - 1H totals: "Over N 1H points scored" → same

    ``scan_in`` (LAT-P154): the candidate scan `_resolve_kalshi_from_scores`
    already ran, as ``{"candidates": rows, "locked_market_ids": set}``. The
    statement below is byte-identical in FROM/WHERE/HAVING to that one and cost
    a measured 46 s on production — running it twice per cycle was 46 s of the
    397 s `score_resolution` phase for nothing.

    Reusing it is EXACT, not approximate. The only way a market can drop out of
    the set between the two runs is by acquiring an outcome that is
    ``is_winner AND resolution_source NOT IN (overwritable)``; the sibling
    resolver's only writes stamp 'game_score', which is not overwritable, so
    the markets it set a True on are precisely the ones the re-run would have
    dropped — and it hands them over as ``locked_market_ids``. When ``scan_in``
    is absent (standalone/tests) the statement runs as before.
    """
    stats = {
        "spread": 0,
        "total": 0,
        "h1_spread": 0,
        "h1_total": 0,
        # #5052: second halves get their OWN counters rather than folding into
        # the 1H or full-game ones. They are a newly-graded population, so a
        # phase summary that cannot separate them cannot show this shipping —
        # and both are added to `resolved` below, which is where #4721's class
        # (a counter nobody sums) would otherwise reappear.
        "h2_spread": 0,
        "h2_total": 0,
        "no_plays": 0,
        "no_parse": 0,
        # #4923: a market whose question is bounded to a period this function
        # has no score for. Counted, never silent — the class it replaces was
        # invisible precisely because a wrong grade looks like a grade.
        "refused_period": 0,
        # CERT-499: a refusal that is not counted is a refusal nobody finds. These
        # two make "the grader declined to attribute this leg" a number in the
        # phase summary instead of silence.
        "team_total_unresolved_legs": 0,
        "team_total_deferred_markets": 0,
        # #2352: the same counter for the SPREAD grader, which gained the same
        # exclusivity rule and therefore the same ability to decline a leg.
        "spread_unresolved_team": 0,
        # #8132: a leg whose existing grade this crowner may not supersede. The
        # board stays in the candidate set (its HAVING cannot see an
        # is_winner=false retraction), so this number is expected to be steady
        # and non-zero rather than draining — it is the guard working, not a
        # backlog. A drop to zero after a repair means the guard came unwired.
        "protected_legs_refused": 0,
        "errors": [],
    }

    reused = (scan_in or {}).get("candidates")
    locked = (scan_in or {}).get("locked_market_ids") or frozenset()

    try:
        async with get_task_session() as session:
            if reused is None:
                result = await session.execute(text("""
                    SELECT fm.id AS market_id, fm.external_id AS ticker,
                           fm.name AS market_name,
                           e.id AS event_id,
                           e.home_team_name, e.away_team_name,
                           e.home_score, e.away_score
                    FROM futures_markets fm
                    JOIN events e ON e.id = fm.event_id
                    JOIN futures_outcomes fo ON fo.market_id = fm.id
                    WHERE fm.status = 'resolved'
                      AND e.status IN ('completed', 'closed')
                      AND e.home_score IS NOT NULL
                      AND e.away_score IS NOT NULL
                      AND fo.current_probability IS NOT NULL
                    GROUP BY fm.id, fm.external_id, fm.name, e.id,
                             e.home_team_name, e.away_team_name,
                             e.home_score, e.away_score
                    HAVING SUM(CASE WHEN fo.is_winner
                               AND fo.resolution_source NOT IN
                                   """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                               THEN 1 ELSE 0 END) = 0
                    LIMIT 100000
                """))
                markets = result.all()
            else:
                markets = [m for m in reused if m.market_id not in locked]

            # Commit incrementally so a long run drains the full backlog (was
            # starved by a 10K row cap vs ~41K selectable, #907) and partial
            # progress survives a timeout/error instead of rolling back the
            # whole batch (gotcha #6). Check is at the top of the loop so the
            # body's many `continue` paths can't skip it.
            block_outcomes: dict = {}
            for i, row in enumerate(markets):
                if i and i % 500 == 0:
                    await session.commit()
                if i % _OUTCOME_PREFETCH_BLOCK == 0:
                    # LAT-P154: one round trip per block instead of one per
                    # market — this loop's per-market fetch was a measured
                    # 102 s of the phase at 91,776 candidates.
                    block_outcomes = await _prefetch_outcomes(
                        session,
                        [m.market_id for m in
                         markets[i:i + _OUTCOME_PREFETCH_BLOCK]],
                    )
                # #4923: the period test used to be `"1h" in ticker_lower`, and
                # a test that only knows one period treats every OTHER period
                # as the whole game. `KXMLS2HTOTAL-…` fell to the `else`
                # branches below and was graded against the FULL-TIME total:
                # production served `Over 1.5 2H goals scored — Won · 100%
                # Settled` on a second half that had one goal. 288 markets /
                # 1,237 outcomes carry a 2H `game_score` grade, 759 of them
                # affirmative; quarters and the MLB first-five windows enter
                # this loop the same way (the candidate regex admits `2htotal`
                # explicitly and catches `2HSPREAD`/`1QSPREAD` on the bare
                # substring `spread`).
                #
                # First halves keep their existing path: `_get_halftime_score`
                # reconstructs a real 1H score and this loop already REFUSES
                # when it cannot (`no_plays`). That refusal was always right;
                # it just had no equivalent for any other period, and none of
                # the others has a reconstructor to call.
                #
                # #5052 BUILDS THE 2H ONE, which is the follow-up the paragraph
                # above promised. Refusal was the right FIRST move, never the
                # destination: 356 settled 2H markets / 1,401 outcomes were
                # questions with knowable answers on which we showed nothing,
                # and the arithmetic (final minus halftime) already existed in
                # `_resolve_kalshi_period_props`. It now lives in
                # `_period_scores`, called by every branch below, so the two
                # loops cannot drift apart on what "2H" means.
                #
                # Quarters and the MLB first-N windows are STILL refused and
                # still counted — see `_RECONSTRUCTABLE_PERIODS`. The failure
                # mode of this change is "still no verdict" (a 2H market whose
                # halftime score cannot be rebuilt falls to `no_plays`, exactly
                # as a 1H one does), never "a wrong one".
                period = _market_period(row.ticker, row.market_name)
                if period is not None and period not in _RECONSTRUCTABLE_PERIODS:
                    stats["refused_period"] += 1
                    continue
                # "" for the whole game, so `stats["spread"]`/`stats["total"]`
                # keep their existing meaning untouched.
                stat_prefix = {"1h": "h1_", "2h": "h2_"}.get(period, "")

                # Get all outcomes for this market (block-prefetched above)
                outcomes_list = block_outcomes.get(row.market_id, [])
                if not outcomes_list:
                    stats["no_parse"] += 1
                    continue

                # Team total: "{Team} over N runs scored" — every leg graded on
                # ITS OWN team and ITS OWN line.
                #
                # CERT-495: this used to pick the FIRST matching leg, derive one
                # boolean from that leg's team/line, and write it to every
                # sibling — the same "flip the siblings" defect #939 fixed for
                # spreads and #947 for totals, left standing in the third branch.
                # A real `KXMLBTEAMTOTAL` carries 14 all-"over" legs across two
                # teams and seven lines, so one leg decided fourteen `is_winner`
                # rows and half of them were wrong by construction. Which half
                # depended on iteration order, which is why LAT-P154's
                # `ORDER BY market_id, id` on the shared prefetch surfaced it.
                #
                # Order-independent by construction now: each write is a pure
                # function of one outcome, so any permutation of `outcomes_list`
                # produces the identical write set. Legs that do not parse are
                # SKIPPED, never assigned another leg's complement — see
                # `_team_total_outcome_is_winner`.
                #
                # `stats["total"]` stays a per-MARKET count, exactly as before,
                # so the phase summary keeps its old meaning; only correctness
                # moves in this change.
                #
                # CERT-499: the write is ALL-OR-NOTHING across the market, and
                # that is the whole point rather than tidiness. `game_score` is
                # not in OVERWRITABLE_WINNER_SOURCES_SQL, and the candidate scan
                # drops any market that already carries a non-overwritable
                # winner — so grading thirteen legs and skipping one does not
                # leave the fourteenth for later, it strands it FOREVER. All 56
                # production `A's` legs were being lost exactly that way. If any
                # leg is a team total we cannot attribute, the market is
                # deferred intact and counted, so it stays a candidate and shows
                # up in the phase summary instead of vanishing silently.
                tt_writes: list[tuple[int, bool]] = []
                tt_unresolved = 0
                for oc in outcomes_list:
                    won = _team_total_outcome_is_winner(
                        oc.name,
                        row.home_team_name,
                        row.away_team_name,
                        row.home_score,
                        row.away_score,
                    )
                    if won is _TEAM_TOTAL_UNRESOLVED:
                        tt_unresolved += 1
                    elif won is not None:
                        tt_writes.append((oc.id, won))
                if tt_unresolved:
                    # Deferred, NOT resolved: write nothing, keep the market in
                    # the candidate set, and make the refusal countable.
                    stats["team_total_unresolved_legs"] += tt_unresolved
                    stats["team_total_deferred_markets"] += 1
                    continue
                if tt_writes:
                    tt_written = 0
                    for _oid, _won in tt_writes:
                        tt_result = await session.execute(
                            text(
                                "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'game_score', last_updated = NOW() WHERE id = :oid AND COALESCE(resolution_source, '') NOT IN " + _GAME_SCORE_LEG_GUARD_SQL
                            ),
                            {"won": _won, "oid": _oid},
                        )
                        if tt_result.rowcount:
                            tt_written += 1
                        else:
                            stats["protected_legs_refused"] += 1
                    if tt_written:
                        stats["total"] += 1
                    continue

                # For spread/total parsing, try each outcome until one matches
                resolved_st = False
                for outcome in outcomes_list:
                    name = outcome.name or ""

                    # Try spread pattern.
                    #
                    # #939: NHL/NBA spread markets carry MULTIPLE independent
                    # "{team} wins by over N" outcomes (e.g. home@1.5, home@2.5,
                    # away@1.5, away@2.5) — they are NOT a complementary Yes/No
                    # pair (gotchas #17, #23). Each outcome wins iff THAT named
                    # team's actual margin exceeds ITS OWN line. The old code
                    # resolved only the first matching outcome, blindly flipped
                    # every sibling to `not won`, and broke — so whole markets
                    # landed all-True or all-False by insertion order (KXNHLSPREAD
                    # game_score: pred 25% but actual 72%). Resolve each outcome
                    # on its own terms; never flip siblings, never break.
                    sm = _SPREAD_RE.search(name)
                    if sm:
                        if period is not None:
                            p_scores = await _period_scores(
                                session,
                                row.event_id,
                                period,
                                row.home_score,
                                row.away_score,
                            )
                            if p_scores is None:
                                stats["no_plays"] += 1
                                resolved_st = True
                                break
                            h_for_spread, a_for_spread = p_scores
                        else:
                            h_for_spread, a_for_spread = row.home_score, row.away_score

                        # Grade THIS outcome on its own named team + line.
                        won = _spread_outcome_is_winner(
                            name,
                            row.home_team_name,
                            row.away_team_name,
                            h_for_spread,
                            a_for_spread,
                        )
                        if won is None:
                            # #2352 / CERT-499: the regex already matched, so this
                            # IS a spread leg and we declined to grade it — almost
                            # always because `_exclusive_team_side` could not tell
                            # the two clubs apart. Count it. A silently-skipped leg
                            # is not deferred for later: `game_score` is not in
                            # OVERWRITABLE_WINNER_SOURCES_SQL and the candidate scan
                            # drops any market already holding one, so once a
                            # SIBLING leg is graded this one is stranded for good.
                            stats["spread_unresolved_team"] += 1
                            continue
                        sp_result = await session.execute(
                            text(
                                "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'game_score', last_updated = NOW() WHERE id = :oid AND COALESCE(resolution_source, '') NOT IN " + _GAME_SCORE_LEG_GUARD_SQL
                            ),
                            {"won": won, "oid": outcome.id},
                        )
                        if sp_result.rowcount:
                            stats[f"{stat_prefix}spread"] += 1
                        else:
                            # #8132: a higher authority already graded this leg.
                            # `resolved_st` still goes True — the leg IS decided,
                            # we merely declined to restate it — so the two
                            # name-token fallbacks below stay out of a board they
                            # have no business re-reading.
                            stats["protected_legs_refused"] += 1
                        resolved_st = True
                        continue

                    # Try total pattern — grade THIS outcome INDEPENDENTLY.
                    #
                    # #947: multi-line totals ("Over 5.5", "Over 6.5", "Under 5.5",
                    # ...) are independent binaries, NOT a complementary pair (same
                    # as spreads, #939). The old code computed `won` for the first
                    # matching outcome and flipped every sibling via
                    # `oc_won = won if oc.id == outcome.id else not won` (the
                    # `is_over` it computed was dead code), so on re-pull it
                    # INVERTED multi-line totals — the total inverter the #945
                    # re-grade band-aided. Grade each outcome on its own
                    # Over/Under + line vs the real total; never flip siblings.
                    if _TOTAL_RE.search(name):
                        if period is not None:
                            p_scores = await _period_scores(
                                session,
                                row.event_id,
                                period,
                                row.home_score,
                                row.away_score,
                            )
                            if p_scores is None:
                                stats["no_plays"] += 1
                                resolved_st = True
                                break
                            h_for_total, a_for_total = p_scores
                        else:
                            h_for_total, a_for_total = row.home_score, row.away_score

                        won = _total_outcome_is_winner(name, h_for_total, a_for_total)
                        if won is None:
                            continue
                        to_result = await session.execute(
                            text(
                                "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'game_score', last_updated = NOW() WHERE id = :oid AND COALESCE(resolution_source, '') NOT IN " + _GAME_SCORE_LEG_GUARD_SQL
                            ),
                            {"won": won, "oid": outcome.id},
                        )
                        if to_result.rowcount:
                            stats[f"{stat_prefix}total"] += 1
                        else:
                            stats["protected_legs_refused"] += 1
                        resolved_st = True
                        continue

                # #5052: a leg that names a MARGIN THRESHOLD is not a
                # team-name winner leg, and the two fallbacks below cannot tell
                # the difference — they intersect tokens with the team names and
                # "Bayern Munich wins the 2H by more than 1.5 goals" contains a
                # team name. If ANY leg on this market states a margin the
                # spread parser could not read, the market is left to
                # `no_parse`: an honest blank, which is what the reader already
                # sees, instead of a permanent `game_score` answer to a question
                # nobody asked. See `_MARGIN_CLAIM_RE`.
                margin_claim = any(
                    _MARGIN_CLAIM_RE.search(oc.name or "") for oc in outcomes_list
                )

                # Fallback: team-name-only outcomes on 2-outcome markets
                # (e.g., "Penn" on KXNCAAMBGAME, "California" on KXNCAAMB1HWINNER)
                if not resolved_st and not margin_claim and len(outcomes_list) == 2:
                    home_tokens = (
                        set(row.home_team_name.lower().split())
                        if row.home_team_name
                        else set()
                    )
                    away_tokens = (
                        set(row.away_team_name.lower().split())
                        if row.away_team_name
                        else set()
                    )

                    if period is not None:
                        p_scores = await _period_scores(
                            session,
                            row.event_id,
                            period,
                            row.home_score,
                            row.away_score,
                        )
                        if p_scores:
                            h_score, a_score = p_scores
                        else:
                            h_score, a_score = None, None
                    else:
                        h_score, a_score = row.home_score, row.away_score

                    if (
                        h_score is not None
                        and a_score is not None
                        and h_score != a_score
                    ):
                        home_won = h_score > a_score
                        for oc in outcomes_list:
                            oc_tokens = set((oc.name or "").lower().split())
                            # #6590: same hole as the moneyline loop — the
                            # measured specimen reached production through
                            # THIS one. `h_score != a_score` is guaranteed
                            # above, so a bare draw is decided.
                            draw_verdict = _draw_leg_verdict(oc.name)
                            if draw_verdict == "refuse":
                                continue
                            if draw_verdict is False:
                                won = False
                            else:
                                is_home = bool(oc_tokens & home_tokens) and not bool(
                                    oc_tokens & away_tokens
                                )
                                is_away = bool(oc_tokens & away_tokens) and not bool(
                                    oc_tokens & home_tokens
                                )
                                if is_home:
                                    won = home_won
                                elif is_away:
                                    won = not home_won
                                else:
                                    continue
                            tw_result = await session.execute(
                                text(
                                    "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'game_score', last_updated = NOW() WHERE id = :oid AND COALESCE(resolution_source, '') NOT IN " + _GAME_SCORE_LEG_GUARD_SQL
                                ),
                                {"won": won, "oid": oc.id},
                            )
                            if not tw_result.rowcount:
                                stats["protected_legs_refused"] += 1
                            resolved_st = True
                        if resolved_st:
                            stats["spread"] += 1

                # Fallback: 3-outcome winner markets with a Tie (Team A / Team B / Tie)
                # e.g. KXNCAAMB1HWINNER has 3 outcomes, so the len==2 fallback above
                # skips it entirely and these sit at pass2_guess. Resolve from
                # (half-time, for 1H) scores including the tie case. Purely additive —
                # the 2-outcome path is untouched.
                if not resolved_st and not margin_claim and len(outcomes_list) == 3:
                    if period is not None:
                        p_scores = await _period_scores(
                            session,
                            row.event_id,
                            period,
                            row.home_score,
                            row.away_score,
                        )
                        h_score, a_score = p_scores if p_scores else (None, None)
                    else:
                        h_score, a_score = row.home_score, row.away_score

                    decision = _decide_three_way_winner(
                        [oc.name for oc in outcomes_list],
                        row.home_team_name,
                        row.away_team_name,
                        h_score,
                        a_score,
                    )
                    if decision is not None:
                        for idx, oc in enumerate(outcomes_list):
                            tt_result = await session.execute(
                                text(
                                    "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'game_score', last_updated = NOW() WHERE id = :oid AND COALESCE(resolution_source, '') NOT IN " + _GAME_SCORE_LEG_GUARD_SQL
                                ),
                                {"won": decision[idx], "oid": oc.id},
                            )
                            if not tt_result.rowcount:
                                stats["protected_legs_refused"] += 1
                        resolved_st = True
                        stats["spread"] += 1

                if not resolved_st:
                    stats["no_parse"] += 1

            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Kalshi spread/total resolution error: %s", e)

    # #5052: the h2_* counters are summed here, not merely stored. A phase that
    # grades 1,401 new outcomes and reports the same `resolved` as before is
    # #4721's class — work done and discarded at the reporting line.
    resolved = (
        stats["spread"]
        + stats["total"]
        + stats["h1_spread"]
        + stats["h1_total"]
        + stats["h2_spread"]
        + stats["h2_total"]
    )
    logger.info(
        "Kalshi spread/total resolution: %d resolved (spread=%d, total=%d, "
        "h1_spread=%d, h1_total=%d, h2_spread=%d, h2_total=%d), %d no_plays, "
        "%d refused_period, %d protected_legs_refused, %d no_parse, %d errors",
        resolved,
        stats["spread"],
        stats["total"],
        stats["h1_spread"],
        stats["h1_total"],
        stats["h2_spread"],
        stats["h2_total"],
        stats["no_plays"],
        stats["refused_period"],
        stats["protected_legs_refused"],
        stats["no_parse"],
        len(stats["errors"]),
    )
    return stats


async def _regrade_golf_extra_winners():
    """#938: Clear stale settlement_sync EXTRA winners on golf field markets.

    settlement_sync set is_winner=(current_probability>=0.95) for ALL golf
    outcomes; on illiquid multi-candidate fields the "price" is a stale one-
    sided YES-ask (candidates frozen at 99% with no bid/trade), so it promoted
    bogus extra winners ON TOP of DataGolf's correct winner(s). The settlement_
    sync block in _backfill_all_winners now guards against this AND re-grades,
    but that block lives deep in the 14-min pipeline and is starved before it
    runs (same #898 starvation that forced authoritative resolution to the top).

    DISPATCH (#5111, corrected 2026-09-11). This used to end "running the
    idempotent re-grade here, in the fast resolve_winners task, guarantees it
    executes" — and that guarantee was void from 2026-07-06, when the
    resolve_winners beat was retired (#991), until #5111. The escape from #898
    starvation was real and is preserved: the call now lives in
    `_backfill_all_winners`'s resolver-hygiene block, ABOVE the first
    `_cannot_afford` gate, so it cannot be starved by the maintenance tail.
    Moving it below any gate restores the exact bug this function was written to
    escape — CERT-2585 blocked #5111's first attempt for doing precisely that,
    and the measurement that settles the placement is in the block's own comment
    in `_backfill_all_winners`. `test_dark_repairs_run_before_first_budget_exit`
    is what now stops it a third time.

    Flips ONLY settlement_sync extras to False, and only on markets that retain
    an authoritative (leaderboard/api/datagolf/score) winner — never the
    authoritative winner itself, never winner-less (gotcha #21: no bulk reset).
    Write-on-change; scoped to the golf field cohort (no broad in-memory pull,
    #899 OOM caution).
    """
    stats = {"cleared": 0, "errors": []}
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET is_winner = false, last_updated = NOW()
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'kalshi'
                      AND fm.llm_sport_category = 'golf'
                      AND fm.status = 'resolved'
                      AND fo.is_winner = true
                      AND fo.resolution_source = 'settlement_sync'
                      AND EXISTS (
                          SELECT 1 FROM futures_outcomes fo2
                          WHERE fo2.market_id = fm.id
                            AND fo2.is_winner = true
                            -- #845 batch 3: bespoke golf "a real authoritative/
                            -- deterministic winner exists" set — intentionally
                            -- NOT the full authority tier (golf never resolves via
                            -- box_score/scoring_plays/clob_*), so it is kept
                            -- context-specific rather than force-fit to the
                            -- ladder. Dropped the dead 'datagolf' source (never
                            -- written — resolution_source uses datagolf_settlement
                            -- / datagolf_matchup; verified absent from prod).
                            AND fo2.resolution_source IN
                                ('leaderboard', 'api_settlement',
                                 'datagolf_matchup', 'game_score')
                      )
                """))
            stats["cleared"] = r.rowcount
            await session.commit()
        if stats["cleared"]:
            logger.info(
                "Golf extra-winner re-grade (#938): cleared %d stale settlement_sync winners",
                stats["cleared"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Golf extra-winner re-grade error: %s", e)
    return stats


async def _regrade_kalshi_nhl_spread_inversions():
    """#939: One-shot, idempotent re-grade of NHL spread outcomes left inverted
    by the OLD complementary spread resolver.

    The prior logic resolved only the first matching "{team} wins by over N"
    outcome, flipped every sibling to ``not won``, and broke — so whole
    KXNHLSPREAD markets were marked all-True or all-False by insertion order
    (game_score cohort: predicted 25% but actual win rate ~72%). The resolver
    is now fixed to grade each outcome independently, but the already-resolved
    rows are pinned True/False and the main resolver's HAVING clause skips any
    market that still holds a game_score ``is_winner=True`` — so they never get
    re-pulled. This corrects them directly.

    Each outcome wins iff the named team's actual margin exceeds ITS OWN line.
    Scoped to the Kalshi NHL/NBA/MLB SPREAD game_score cohort and write-on-change.
    (#944: broadened from NHL-only — the #939 complementary-flip fix shipped the
    generic resolver but only NHL got this targeted re-grade, so NBA/MLB spread
    game_score stayed inverted ~63-72%; the main resolver's HAVING clause skips
    already-resolved markets, so they were never re-pulled. This also re-resolves
    markets whose event_id was corrected by the #944 relink against the now-right
    game.) resolution_source stays ``game_score`` — re-resolve from authoritative
    scores in place, never a bare ``is_winner`` reset (gotcha #21, #899 cohort scope).

    #2352: the ticker scope is now EVERY full-game Kalshi spread family, not just
    NHL/NBA/MLB. This rail is the only thing that can repair a wrong ``game_score``
    spread row — that source is not in ``OVERWRITABLE_WINNER_SOURCES_SQL``, so the
    main resolver's candidate scan will never pull the market again. Measured
    2026-08-30 over all 17,064 production rows: the shared-city collision left 39
    rows wrong, and the old ``^KX(NHL|NBA|MLB)SPREAD`` scope could only reach 21 of
    them. The other 18 (17 ``KXNCAAMBSPREAD``, 1 ``KXMLSSPREAD``) were unreachable —
    and NCAAMB is both the largest family (6,972 rows) and the one the
    ``SHARED_CITY_DIFFERENT_CLUB`` catalogue names twice (Boston College / Boston
    University). Measured cost of the widening: 2,576 ms -> 2,678 ms.

    CERT-506: the widening's period exclusion is derived from
    ``_PERIOD_TICKER_PATTERN`` rather than hand-written here. The first version
    hand-wrote it and omitted **F5** — Kalshi's MLB first-five-innings family,
    which this very module classifies as period work eleven hundred lines below.
    No `KXMLBF5SPREAD` row is in the `game_score` cohort today (measured: 0 of
    20,632), so nothing was mis-graded, but they were being admitted to the query
    and kept out only by two ACCIDENTS — their outcome names read
    "Arizona -1.5 first 5 innings" and so miss ``_SPREAD_RE``, and none of them
    carries a `game_score` winner. Neither is a filter anyone chose, and both
    would fail open the day Kalshi changes its outcome wording. Three filters
    now, all deliberate: the SQL ticker predicate, the same pattern re-applied in
    Python so the two cannot drift, and the independent NAME test.
    """
    stats = {
        "checked": 0,
        "flipped": 0,
        "skipped_period": 0,
        "unresolved": 0,
        "errors": [],
    }
    try:
        async with get_task_session() as session:
            rows = await session.execute(text("""
                SELECT fo.id AS oid, fo.name AS oc_name, fo.is_winner AS cur,
                       fm.external_id AS ticker,
                       e.home_team_name AS home, e.away_team_name AS away,
                       e.home_score AS hs, e.away_score AS as_
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                JOIN events e ON e.id = fm.event_id
                WHERE fm.source = 'kalshi'
                  AND fm.external_id ~ 'SPREAD'
                  AND fm.external_id !~ '""" + _PERIOD_TICKER_PATTERN + """'
                  AND fo.resolution_source = 'game_score'
                  AND e.home_score IS NOT NULL
                  AND e.away_score IS NOT NULL
            """))
            for r in rows.all():
                stats["checked"] += 1
                # CERT-506: re-apply the SAME pattern in Python. The SQL
                # predicate and this guard are built from one literal, so they
                # cannot drift, and a row that reaches here with a period ticker
                # means the database's regex flavour disagreed with Python's —
                # which is a thing to find out about, not to grade through.
                if _PERIOD_TICKER_RE.search(r.ticker or ""):
                    stats["skipped_period"] += 1
                    continue
                # #2352: this rail holds only the FULL-TIME score, and `_SPREAD_RE`
                # deliberately also matches Kalshi's halftime shape ("Detroit wins
                # the 1H by over 9.5 points") because the MAIN resolver grades
                # those against a reconstructed halftime score. The ticker
                # predicate above already excludes `KXNBA1HSPREAD` /
                # `KXNCAAMB1HSPREAD` (3,098 production rows); this NAME test is the
                # second, independent filter, and unlike the ticker pattern it
                # cannot be fooled by a Kalshi family we have not seen yet.
                if _PERIOD_SPREAD_NAME_RE.search(r.oc_name or ""):
                    stats["skipped_period"] += 1
                    continue
                won = _spread_outcome_is_winner(
                    r.oc_name, r.home, r.away, r.hs, r.as_
                )
                if won is None:
                    # #2352 / CERT-499's lesson: a leg we decline to grade must be
                    # COUNTED, not silently dropped. `game_score` is not
                    # overwritable, so a row this rail refuses keeps whatever it
                    # already holds, forever — the refusal IS the final state and
                    # it must be visible in the task verdict.
                    stats["unresolved"] += 1
                    continue
                # write-on-change: skip rows already on the correct side
                if r.cur is not None and bool(r.cur) == won:
                    continue
                await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = :won, last_updated = NOW() WHERE id = :oid"
                    ),
                    {"won": won, "oid": r.oid},
                )
                stats["flipped"] += 1
            await session.commit()
        if stats["flipped"]:
            logger.info(
                "NHL spread inversion re-grade (#939): flipped %d of %d game_score outcomes",
                stats["flipped"],
                stats["checked"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("NHL spread inversion re-grade error: %s", e)
    return stats


async def _regrade_kalshi_total_inversions():
    """#945/#5055: idempotent re-grade of Kalshi full-game TOTAL game_score
    outcomes that are stale/inverted vs the linked event's final score.

    Scope is `_TOTAL_REGRADE_SCOPE_RE` — read its comment before adding a league,
    because the `^KX(...)TOTAL` anchoring is what keeps PERIOD series out, and a
    period series here would grade first-half legs against the full-game score.

    #5055 widened the alternation from NHL/NBA/MLB to the measured-dirty
    families. The three original leagues are the control that this rail works:
    running every 2h since #945, they disagree with a recomputation on 0.0% /
    0.2% / 0.9% of rungs, while college basketball — same bug, never in scope —
    disagreed on 64.2%. Widening repairs 563 self-refuting ladders (~4,500
    verdicts). The 368 that remain are named in #5055 and are NOT reachable
    here: 224 are period markets needing a period-score source, 30 are tennis
    `Total Games` (whose unit `_TOTAL_RE` does not parse), and the rest lack a
    linked event score.

    Mirrors the spread re-grade (#939/#944). Kalshi TOTAL game_score `is_winner`
    was set by the old complementary-flip bug and/or against pre-#944-relink
    events, and the spread/total resolver's HAVING clause skips already-resolved
    markets so these were never re-pulled (2026-06-17: KXMLBTOTAL 67.9%,
    KXNBATOTAL 67.4%, KXNHLTOTAL 49.7% disagree vs final scores; the #755 re-null
    regex excludes plain "TOTAL", so #944's relink did not churn them). #944 has
    already corrected the event links, so recomputing from the linked event's
    home+away total is sound.

    "Over/Under N scored" wins per gotcha #17 (OVER unless Under/No). Write-on-
    change; resolution_source STAYS game_score; never a bare reset (gotcha #21).
    Bounded to the KXxxxTOTAL game_score cohort (#899).

    DISPATCH (#5111, corrected 2026-09-11). This used to say "runs in
    resolve_winners (the fast every-2h path)". That beat entry was retired
    2026-07-06 (#991), so from then until #5111 this rail did not run AT ALL, and
    #5055's widening repaired nothing. It is now called from
    `_backfill_all_winners`'s resolver-hygiene block (every 6h), which is its only
    live caller; `_resolve_winners_only` still calls it but nothing dispatches
    that. If you remove the hygiene-block call, this rail goes dark again silently
    — `test_dark_repairs_are_dispatched_5111` is what stops that.

    The old warning here — "Do NOT trigger the broad backfill_winners to refresh
    — its #755 re-null churns the cohort" — was half right, and the sentence four
    lines above claiming the re-null "excludes plain TOTAL" was half wrong. Both
    were reasoning about the league prefix. Measured 2026-09-11: the re-null was
    unanchored over the whole external_id and reached 611 of 14,337 cohort rungs
    via accidental team-abbreviation substrings (`DE-TB-OS`, `SD-STL`). That was
    #5116, the re-null's defect and not this rail's; it is FIXED — the re-null now
    anchors its short tokens to the ticker's family segment
    (`_ML_REPAIR_NON_MONEYLINE_SQL`), so this cohort is no longer churned and the
    old warning no longer applies.
    """
    stats = {"checked": 0, "flipped": 0, "errors": []}
    try:
        async with get_task_session() as session:
            rows = await session.execute(text("""
                SELECT fo.id AS oid, fo.name AS oc_name, fo.is_winner AS cur,
                       e.home_score AS hs, e.away_score AS as_
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                JOIN events e ON e.id = fm.event_id
                WHERE fm.source = 'kalshi'
                  AND fm.external_id ~ :league_re
                  AND fo.resolution_source = 'game_score'
                  AND e.home_score IS NOT NULL
                  AND e.away_score IS NOT NULL
            """), {"league_re": _TOTAL_REGRADE_SCOPE_RE})
            for r in rows.all():
                stats["checked"] += 1
                won = _total_outcome_is_winner(r.oc_name, r.hs, r.as_)
                if won is None:
                    continue
                # write-on-change: skip rows already on the correct side
                if r.cur is not None and bool(r.cur) == won:
                    continue
                await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = :won, last_updated = NOW() WHERE id = :oid"
                    ),
                    {"won": won, "oid": r.oid},
                )
                stats["flipped"] += 1
            await session.commit()
        if stats["flipped"]:
            logger.info(
                "Kalshi TOTAL inversion re-grade (#945): flipped %d of %d game_score outcomes",
                stats["flipped"],
                stats["checked"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Kalshi TOTAL inversion re-grade error: %s", e)
    return stats


#: "Under 2.5" / "over 2.5 goals" — the word, not a name that starts with it.
_UNDER_OVER_RE = re.compile(r"^(under|over)(?![a-z])", re.IGNORECASE)


def _under_over_line(name: str | None) -> tuple[str, str] | None:
    """``(side, line)`` for an Under/Over or No/Yes leg, else ``None``. Pure.

    ``line`` is every number the name carries, in order, so "Under 2.5" and
    "Over 2.5" share a line and "Over 3.5" does not. A name with no number is
    its own line, and Yes/No never shares one with Under/Over.
    """
    if name in ("Yes", "No"):
        return ("over" if name == "Yes" else "under"), "yes/no"
    word = _UNDER_OVER_RE.match(name or "")
    if not word:
        return None
    return word.group(1).lower(), " ".join(re.findall(r"[0-9]+(?:\.[0-9]+)?", name))


def _unders_holding_their_overs_value(legs) -> list:
    """The Under/No legs of ONE market that hold their OWN Over/Yes value. Pure.

    A line counts only when the market has exactly one Under and one Over at
    it. Such an Under is turned when its value is the Over's (within 0.02), it
    is a real price away from even, and turning it brings the pair NEARER to
    adding up to one. That last clause is what makes a second run a no-op for
    every pair: a turned leg fails it by construction, near even included.
    """
    lines: dict[str, dict[str, list]] = {}
    for leg in legs:
        found = _under_over_line(leg.name)
        if found:
            side, line = found
            lines.setdefault(line, {"under": [], "over": []})[side].append(leg)
    turned = []
    for sides in lines.values():
        if len(sides["under"]) != 1 or len(sides["over"]) != 1:
            continue
        leg, over = sides["under"][0], sides["over"][0]
        if leg.cp is None or over.cp is None:
            continue
        u, o = Decimal(str(leg.cp)), Decimal(str(over.cp))
        if not Decimal("0.001") < u < Decimal("0.999"):
            continue
        if Decimal("0.49") <= u <= Decimal("0.51"):
            continue
        if abs(u - o) >= Decimal("0.02") or abs(u + o - 1) <= abs(u - o):
            continue
        turned.append(leg)
    return turned


#: Legs of every market where an Under/No sits on the value of an Over/Yes that
#: carries the same numbers. Only narrows what is read; the rule above decides.
_UNDER_SIGNFLIP_LEGS_SQL = """
    SELECT fo.id, fo.market_id, fo.name, fo.calibration_probability AS cp
    FROM futures_outcomes fo
    WHERE (fo.name ILIKE 'under%' OR fo.name ILIKE 'over%'
           OR fo.name IN ('Yes', 'No'))
      AND fo.market_id IN (
          SELECT u.market_id
          FROM futures_outcomes u
          JOIN futures_markets m ON m.id = u.market_id
          WHERE m.source = 'polymarket'
            AND (u.name ILIKE 'under%' OR u.name = 'No')
            AND u.calibration_probability > 0.001
            AND u.calibration_probability < 0.999
            AND (u.calibration_probability < 0.49
                 OR u.calibration_probability > 0.51)
            AND EXISTS (
                SELECT 1 FROM futures_outcomes o
                WHERE o.market_id = u.market_id
                  AND o.id <> u.id
                  AND (o.name ILIKE 'over%' OR o.name = 'Yes')
                  AND o.calibration_probability IS NOT NULL
                  AND ABS(u.calibration_probability
                          - o.calibration_probability) < 0.02
                  AND regexp_replace(u.name, '[^0-9.]+', ' ', 'g')
                      = regexp_replace(o.name, '[^0-9.]+', ' ', 'g')
            )
      )
"""

#: One leg, and only while it still holds the value the rule was read on.
_UNDER_SIGNFLIP_TURN_SQL = """
    UPDATE futures_outcomes
    SET calibration_probability = 1.0 - calibration_probability,
        opening_probability = CASE
            WHEN opening_probability IS NOT NULL
                 AND opening_probability > 0.001
                 AND opening_probability < 0.999
            THEN 1.0 - opening_probability
            ELSE opening_probability
        END,
        last_updated = NOW()
    WHERE id = :id
      AND calibration_probability = :cp
"""


async def _regrade_polymarket_under_signflip():
    """#137 Item 1: fix the Polymarket "Under"/"No" sign-flip class.

    The decomposed-game-market writer (polymarket.py) stamped the OVER/YES side's
    probability as the Under/No outcome's opening_probability, and wrote no
    snapshot for the Under side, so calibration_probability (which falls back to
    opening_probability) inherited the wrong side. Signature: the Under/No
    outcome's cp equals its Over/Yes sibling's cp (both hold the over prob)
    instead of summing to ~1.

    Verified in prod (2026-07-08): 26,756 such poly outcomes, cp==over sibling,
    winning only ~25% (graded subset ~54% ≈ balanced — the low aggregate is a
    separate under-grading gap, NOT touched here per gotcha #21). The Under's
    current_probability already holds the correct value (1 - over), confirming
    the flip is right.

    Fix: flip BOTH calibration_probability and opening_probability to 1 - value
    (flipping only cp would spuriously flip price_moved to TRUE, since it compares
    cp vs opening). The Over/Yes sibling is already correct, so flipping only the
    Under/No side restores sum≈1.

    #16296 — an Under is compared with ITS OWN Over and no other. It used to be
    compared with every Over in the market, so a market with lines at 70/30 and
    30/70 was wrong after one run and right after the next: 175 or 177 stored
    chances turned over on 23 of 25 runs, under a note here that said a re-run
    was a no-op. The rule is `_unders_holding_their_overs_value`; a market such
    a run left wrong is put right by the first run of it, and stays.
    Excludes the both-sides=1.0 class (handled by the opening-artifact repair).
    """
    stats = {"markets_read": 0, "cp_flipped": 0, "errors": []}
    try:
        async with get_task_session() as session:
            by_market: dict[int, list] = {}
            for leg in (await session.execute(text(_UNDER_SIGNFLIP_LEGS_SQL))).all():
                by_market.setdefault(leg.market_id, []).append(leg)
            stats["markets_read"] = len(by_market)
            for legs in by_market.values():
                for leg in _unders_holding_their_overs_value(legs):
                    result = await session.execute(
                        text(_UNDER_SIGNFLIP_TURN_SQL), {"id": leg.id, "cp": leg.cp}
                    )
                    stats["cp_flipped"] += result.rowcount
            await session.commit()
        if stats["cp_flipped"]:
            logger.info(
                "Polymarket Under sign-flip re-grade (#137): flipped %d outcomes "
                "in %d markets read",
                stats["cp_flipped"],
                stats["markets_read"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Polymarket Under sign-flip re-grade error: %s", e)
    return stats


async def _unresolve_datagolf_premature():
    """#137 Item 2a: un-resolve DataGolf markets resolved before their event.

    A live-completion heuristic / schedule glitch flipped some DataGolf markets to
    status='resolved' and copied opening_probability into calibration_probability
    (cp=1.0) while the tournament's resolution_date is still in the FUTURE and no
    authoritative resolution_source was ever attached. Verified in prod
    (2026-07-08): 230 outcomes across 10 markets, all is_winner=false.

    These were never validly resolved, so reverting is correct (NOT a bulk reset
    of real winners — gotcha #21). Revert the market to 'open' and null the bogus
    calibration_probability so it leaves the calibration curve until the event
    actually resolves. is_winner is left as-is (already false; we never guess).
    """
    stats = {"markets_reopened": 0, "cp_nulled": 0, "errors": []}
    try:
        async with get_task_session() as session:
            null_res = await session.execute(text("""
                UPDATE futures_outcomes fo
                SET calibration_probability = NULL, last_updated = NOW()
                FROM futures_markets fm
                WHERE fo.market_id = fm.id
                  AND fm.source = 'datagolf'
                  AND fm.status = 'resolved'
                  AND fm.resolution_date > NOW()
                  AND fo.resolution_source IS NULL
                  AND fo.calibration_probability IS NOT NULL
            """))
            mkt_res = await session.execute(text("""
                UPDATE futures_markets fm
                SET status = 'open', settled_at = NULL
                WHERE fm.source = 'datagolf'
                  AND fm.status = 'resolved'
                  AND fm.resolution_date > NOW()
                  AND EXISTS (
                      SELECT 1 FROM futures_outcomes fo
                      WHERE fo.market_id = fm.id
                        AND fo.resolution_source IS NULL
                  )
            """))
            await session.commit()
            stats["cp_nulled"] = null_res.rowcount
            stats["markets_reopened"] = mkt_res.rowcount
        if stats["cp_nulled"] or stats["markets_reopened"]:
            logger.info(
                "DataGolf premature un-resolve (#137): reopened %d markets, "
                "nulled %d cp",
                stats["markets_reopened"],
                stats["cp_nulled"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("DataGolf premature un-resolve error: %s", e)
    return stats


async def _null_impossible_both_sides_openings():
    """#137 Item 2b: null impossible both-sides=1.0 binary openings.

    A binary market cannot have BOTH outcomes open at probability 1.0 — that is a
    corrupt/settled-placeholder capture (the same poly writer bug, now fixed at
    source with a 0<prob<1 opening guard). Verified in prod (2026-07-08): 19,653
    such binaries = 39,306 outcomes. Leaving them poisons both the calibration
    curve (adj_opening = COALESCE(cp, opening) = 1.0) and the price_moved
    dimension.

    Null opening_probability (+ its odds/source) on every outcome of a both-1.0
    binary. Also null calibration_probability where it is likewise an impossible
    1.0 — otherwise nulling only the opening would flip price_moved to TRUE
    (cp NOT NULL vs opening NULL) and keep an impossible certain price in the
    curve. Real sub-1.0 closing lines (a tiny tail) are kept.
    """
    stats = {"openings_nulled": 0, "cp_nulled": 0, "errors": []}
    try:
        async with get_task_session() as session:
            # Null impossible-certain cp FIRST, while openings still = 1.0 so the
            # both-1.0 binaries are still identifiable. Any cp>=0.999 in such a
            # binary is impossible and would trip price_moved once its opening is
            # nulled below.
            cp_res = await session.execute(text("""
                UPDATE futures_outcomes fo
                SET calibration_probability = NULL, last_updated = NOW()
                WHERE fo.calibration_probability >= 0.999
                  AND fo.market_id IN (
                      SELECT market_id FROM futures_outcomes
                      GROUP BY market_id
                      HAVING COUNT(*) = 2
                         AND SUM(CASE WHEN opening_probability >= 0.999
                                      THEN 1 ELSE 0 END) = 2
                  )
            """))
            # Then null the impossible both-1.0 openings themselves.
            open_res = await session.execute(text("""
                UPDATE futures_outcomes fo
                SET opening_probability = NULL,
                    opening_american_odds = NULL,
                    opening_captured_at = NULL,
                    opening_source = NULL,
                    last_updated = NOW()
                WHERE fo.opening_probability IS NOT NULL
                  AND fo.market_id IN (
                      SELECT market_id FROM futures_outcomes
                      GROUP BY market_id
                      HAVING COUNT(*) = 2
                         AND SUM(CASE WHEN opening_probability >= 0.999
                                      THEN 1 ELSE 0 END) = 2
                  )
            """))
            await session.commit()
            stats["cp_nulled"] = cp_res.rowcount
            stats["openings_nulled"] = open_res.rowcount
        if stats["openings_nulled"] or stats["cp_nulled"]:
            logger.info(
                "Impossible both-1.0 opening repair (#137): nulled %d openings, "
                "%d cp",
                stats["openings_nulled"],
                stats["cp_nulled"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Impossible both-1.0 opening repair error: %s", e)
    return stats


async def _correct_both_winner_guess_side():
    """#997: demote the GUESS side of a both-winner mutually-exclusive binary.

    A mutually-exclusive 2-outcome market (moneyline, set-winner, head-to-head)
    can have exactly ONE winner. Verified in prod (2026-07-09): 580 outcomes sit
    in such markets where BOTH outcomes are is_winner=true — one graded by an
    authoritative source (clean_resolution / game_score) and the other by a
    tier-0 guess (pass2_guess). The guess wrongly stood as a co-winner, poisoning
    calibration (two winners summing >1). Examples: "Missouri at Arkansas"
    (game_score=Missouri, pass2_guess=Arkansas both won), tennis Set-1 winners.

    Fix (authority ladder, #845): flip the guess side to is_winner=false when its
    sibling is a strictly-higher-authority winner. A guess must never overwrite
    or co-exist with a non-guess resolution (#754 poison guard). We do NOT assert
    a NEW winner (the authoritative side already IS the winner) and we do NOT
    touch resolution_source — only the wrong is_winner flag flips, so the write
    is minimal and idempotent (once is_winner=false the row no longer matches).

    Deliberately narrow — the guess side is SINGLE_WINNER_GUESS_SOURCES
    (pass3_threshold EXCLUDED: cumulative-threshold ladders like "Over 3.5 maps"
    + "Over 4.5 maps" are LEGITIMATELY both-YES). The sibling must be a non-guess
    (GUESS_FAMILY_SOURCES excluded, incl. pass3_threshold) winner, so both-guess
    and both-authoritative both-winner markets are left for evidence review, never
    guessed at (gotcha #21). mutually_exclusive=false ladders are skipped too.

    Queue #167 Item 2 (#999): the "tennis shape" extension. Polymarket neg_risk
    winner-partition markets (multi-outcome "Who wins X?") stamp their "Other"/
    field and untraded-longshot outcomes at a flat opening_probability = 1.0 that
    never moved (current_probability ≈ 1.0), and the heuristic resolver then marks
    every ~1.0 outcome is_winner=true. Result: a market with the GENUINE champion
    (opening a real longshot → converged to ~1.0) co-crowned with 1..N degenerate
    flat-1.0 placeholders — e.g. "2026 Women's Wimbledon Winner" crowned both
    Linda Nosková (0.008 → 0.9995, the real winner) and "Other" (1.0 → 1.0), and
    "2026 Seoul Mayoral Election Winner" crowned 52 flat placeholders + 1 real.
    These are neither a 2-outcome market nor a guess-side sibling, so the block
    above skips them. The second pass demotes the flat-1.0 placeholder co-winners
    ONLY in markets that also hold a genuinely-converged winner (opening < 0.9 →
    current ≥ 0.9), so ≥1 real champion always survives (gotcha #21: we never
    leave a market winnerless, never re-resolve, never touch resolution_source —
    only the degenerate co-winner flags flip; idempotent). This also rescues the
    market back into the calibration curve (winner-count → 1, no longer dropped by
    the malformed-binary filter).
    """
    stats = {
        "flipped": 0,
        "candidates": 0,
        "batches": 0,
        "placeholder_flipped": 0,
        "placeholder_candidates": 0,
        "errors": [],
    }
    try:
        # Read-side FIRST: identify the guess-side winner outcomes to demote. The
        # heavy correlated predicate (two self-subqueries over futures_outcomes)
        # runs ONCE here as a ~3s read, NOT re-planned per-row inside a long-held
        # UPDATE. The original single monolithic UPDATE evaluated the correlated
        # subqueries while acquiring row locks (contending with the live poller)
        # and ran >120s every cycle, tripping the task soft_time_limit before it
        # could commit — so it NEVER once flipped a row in prod (#997/#157). We
        # never assert a NEW winner (the authoritative sibling already IS the
        # winner) and never touch resolution_source (#754 poison guard); only the
        # wrong is_winner flag flips, so the write is minimal and idempotent.
        # The double-correlated-subquery read is the longest uninterrupted op and
        # is what re-blew the 120s soft limit (SoftTimeLimitExceeded, consec 19,
        # last success 2026-07-10). Bound it with a per-statement statement_timeout
        # WELL under the soft limit so a slow plan aborts cleanly (caught here →
        # empty candidate set this cycle, retried next) instead of tripping the
        # Celery limit and recording a task failure. This is the budget-guard
        # inner-op fix, not a soft-limit widen. Isolated try so a slow guess-side
        # read never starves the placeholder pass below.
        ids: list = []
        try:
            async with get_task_session() as session:
                await session.execute(text("SET LOCAL statement_timeout = '50s'"))
                rows = await session.execute(text("""
                    SELECT u.id
                    FROM futures_outcomes u
                    JOIN futures_markets m ON u.market_id = m.id
                    WHERE m.mutually_exclusive = true
                      AND u.is_winner = true
                      AND u.resolution_source IN """ + SINGLE_WINNER_GUESS_SOURCES_SQL + """
                      AND (SELECT COUNT(*) FROM futures_outcomes c
                           WHERE c.market_id = u.market_id) = 2
                      AND EXISTS (
                          SELECT 1 FROM futures_outcomes o
                          WHERE o.market_id = u.market_id
                            AND o.id <> u.id
                            AND o.is_winner = true
                            AND o.resolution_source IS NOT NULL
                            AND o.resolution_source NOT IN """ + GUESS_FAMILY_SOURCES_SQL + """
                      )
                """))
                ids = [r[0] for r in rows.fetchall()]
        except Exception as e:
            stats["errors"].append(f"guess_read_timeout: {str(e)[:100]}")
            logger.warning("Both-winner guess-side read bailed (bounded): %s", e)
        stats["candidates"] = len(ids)

        # Write-side: tiny id-keyed UPDATEs committed per batch, so partial
        # progress persists and no single statement holds locks long enough to
        # trip the soft limit (bounds the longest uninterrupted op — mirrors the
        # gotcha #13 per-market commit pattern). Idempotent: a row already
        # is_winner=false won't rematch on the next cycle.
        BATCH = 200
        for i in range(0, len(ids), BATCH):
            chunk = ids[i:i + BATCH]
            async with get_task_session() as session:
                result = await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = false, "
                        "last_updated = NOW() "
                        "WHERE id = ANY(:ids) AND is_winner = true"
                    ),
                    {"ids": chunk},
                )
                await session.commit()
                stats["flipped"] += result.rowcount
            stats["batches"] += 1
        if stats["flipped"]:
            logger.info(
                "Both-winner guess-side correction (#997): flipped %d guess "
                "outcomes to loser across %d batches",
                stats["flipped"], stats["batches"],
            )

        # Queue #167 Item 2 (#999): flat-1.0 placeholder co-winner demotion. Same
        # read-first / id-keyed batched-write shape (bounds the longest
        # uninterrupted op). A degenerate winner has opening_probability = 1.0 that
        # never moved (current ≈ 1.0); it is demoted ONLY when its market also
        # holds a genuinely-converged winner (a real longshot opening < 0.9 that
        # rose to current ≥ 0.9), so a true champion always survives (gotcha #21).
        ph_ids: list = []
        try:
            async with get_task_session() as session:
                await session.execute(text("SET LOCAL statement_timeout = '50s'"))
                ph_rows = await session.execute(text("""
                    SELECT u.id
                    FROM futures_outcomes u
                    JOIN futures_markets m ON u.market_id = m.id
                    WHERE m.mutually_exclusive = true
                      AND m.status = 'resolved'
                      AND u.is_winner = true
                      AND u.opening_probability = 1.0
                      AND u.current_probability >= 0.99
                      AND EXISTS (
                          SELECT 1 FROM futures_outcomes o
                          WHERE o.market_id = u.market_id
                            AND o.id <> u.id
                            AND o.is_winner = true
                            AND o.opening_probability < 0.9
                            AND o.current_probability >= 0.9
                      )
                """))
                ph_ids = [r[0] for r in ph_rows.fetchall()]
        except Exception as e:
            stats["errors"].append(f"placeholder_read_timeout: {str(e)[:100]}")
            logger.warning("Both-winner placeholder read bailed (bounded): %s", e)
        stats["placeholder_candidates"] = len(ph_ids)

        for i in range(0, len(ph_ids), BATCH):
            chunk = ph_ids[i:i + BATCH]
            async with get_task_session() as session:
                result = await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = false, "
                        "last_updated = NOW() "
                        "WHERE id = ANY(:ids) AND is_winner = true"
                    ),
                    {"ids": chunk},
                )
                await session.commit()
                stats["placeholder_flipped"] += result.rowcount
            stats["batches"] += 1
        if stats["placeholder_flipped"]:
            logger.info(
                "Both-winner flat-placeholder demotion (#167/#999): flipped %d "
                "degenerate co-winners across mex winner-partition markets",
                stats["placeholder_flipped"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Both-winner guess-side correction error: %s", e)
    return stats


async def _grade_date_passed_binaries():
    r"""Grade open "by <past-date>?" Polymarket binaries whose No side is near-certain.

    Every price grader is gated ``fm.status='resolved'``, so a binary that
    Polymarket left ``open`` (never re-synced to resolved) with a lapsed deadline
    NEVER grades — it sits open forever showing "No 97%" with no is_winner. When the
    deadline is provably in the past (resolution_date < NOW() - 3d) and the No side
    is near-certain (>= 0.95), the event did NOT happen by the stated date, so No
    wins.

    Tightly predicated (gotcha #21 — never guess a winner on a live question):
      - polymarket source, status='open' (never touch resolved/closed markets)
      - resolution_date < NOW() - INTERVAL '3 days' (deadline provably lapsed)
      - market name is a "by <date>?" binary (name ~* '\yby\y' AND name ~ '\?')
      - EXACTLY 2 outcomes, exactly one 'Yes' + one 'No'
      - SUM(is_winner) = 0 (nothing already graded)
      - the No outcome's current_probability >= 0.95 (near-certain the event lapsed)

    Sets No is_winner=true, Yes false, resolution_source='date_passed' (terminal
    tier — overwritable by a later authoritative Gamma/CLOB settlement) and flips
    fm.status='resolved' in the SAME phase so status and winner stay coupled
    ("settled means settled"). Idempotent: once resolved the market no longer
    matches the status='open' read. Verified vs futures
    13792363/13792364/13792365/13792367.
    """
    stats = {"markets": 0, "winners_set": 0, "losers_set": 0, "errors": []}
    try:
        # Read-side FIRST: identify candidate market ids (the grouped predicate runs
        # once), then couple two id-keyed writes per batch so partial progress
        # persists (mirrors the gotcha #13 per-market-commit pattern).
        ids: list = []
        async with get_task_session() as session:
            rows = await session.execute(text(r"""
                SELECT fm.id
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.source = 'polymarket'
                  AND fm.status = 'open'
                  AND fm.resolution_date < NOW() - INTERVAL '3 days'
                  AND fm.name ~* '\yby\y'
                  AND fm.name ~ '\?'
                GROUP BY fm.id
                HAVING COUNT(*) = 2
                   AND SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                   AND SUM(CASE WHEN lower(fo.name) = 'yes' THEN 1 ELSE 0 END) = 1
                   AND SUM(CASE WHEN lower(fo.name) = 'no' THEN 1 ELSE 0 END) = 1
                   AND MAX(CASE WHEN lower(fo.name) = 'no'
                                THEN fo.current_probability END) >= 0.95
                LIMIT 5000
            """))
            ids = [r[0] for r in rows.fetchall()]
        stats["markets"] = len(ids)

        BATCH = 200
        for i in range(0, len(ids), BATCH):
            chunk = ids[i:i + BATCH]
            async with get_task_session() as session:
                # No side wins, Yes side loses; date_passed is terminal-tier so a
                # later authoritative settlement can still overwrite it.
                res = await session.execute(
                    text(
                        "UPDATE futures_outcomes "
                        "SET is_winner = (lower(name) = 'no'), "
                        "resolution_source = 'date_passed', "
                        "last_updated = NOW() "
                        "WHERE market_id = ANY(:ids) "
                        "RETURNING is_winner"
                    ),
                    {"ids": chunk},
                )
                out = res.all()
                stats["winners_set"] += sum(1 for r in out if r[0])
                stats["losers_set"] += sum(1 for r in out if not r[0])
                # Couple status to the winner write (settled means settled).
                await session.execute(
                    text(
                        "UPDATE futures_markets SET status = 'resolved', "
                        "settled_at = COALESCE(settled_at, NOW()) "
                        "WHERE id = ANY(:ids) AND status = 'open'"
                    ),
                    {"ids": chunk},
                )
                await session.commit()
        if stats["winners_set"]:
            logger.info(
                "Date-passed binary grading: resolved %d markets (No wins), "
                "%d winners / %d losers set",
                stats["markets"], stats["winners_set"], stats["losers_set"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Date-passed binary grading error: %s", e)
    return stats


_LADDER_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_outcome_date(name: str):
    """Best-effort (year, month, day) sort key from a by-when ladder outcome name.

    Returns a comparable tuple or None if no date is present. Handles 'July 1',
    'Jul 1', 'July 1, 2026', '2026-07-01', '7/1', '7/1/2026'. Missing year → 0 so
    year-less names still sort by month/day (they only ever compare within one
    ladder). Used ONLY to pick the earliest winner; unparseable names fall back to
    the DB ordinal in the caller.
    """
    if not name:
        return None
    s = name.strip().lower()
    # ISO: 2026-07-01
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    # Month name + day (+ optional year): "july 1", "jul 1, 2026"
    m = re.search(r"\b([a-z]{3,9})\.?\s+(\d{1,2})(?:\s*,?\s*(\d{4}))?\b", s)
    if m and m.group(1) in _LADDER_MONTHS:
        year = int(m.group(3)) if m.group(3) else 0
        return (year, _LADDER_MONTHS[m.group(1)], int(m.group(2)))
    # Numeric M/D(/Y): "7/1", "7/1/2026"
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", s)
    if m:
        year = int(m.group(3)) if m.group(3) else 0
        return (year, int(m.group(1)), int(m.group(2)))
    return None


async def _collapse_bywhen_ladder_winners():
    r"""Collapse a multi-winner by-when date ladder to its single earliest winner.

    ``_backfill_from_current_probability`` crowns EVERY outcome with cp >= 0.95 and
    has no winner-count cap, so a cumulative by-when ladder ("... by July 1?",
    "by July 2?", ...) ends with ALL date outcomes is_winner=true once the event has
    happened. In a single-answer ladder only the earliest satisfied date is the real
    answer; the later dates are trivially-true carryovers that poison calibration
    (SUM winners > 1).

    A mutually_exclusive market with SUM(is_winner) > 1 is a CLEAR invariant
    violation (a single-champion partition can hold exactly one winner) — the one
    case gotcha #21 sanctions correcting. We keep is_winner=true ONLY on the
    earliest-date outcome (date parsed from the outcome name; ties fall back to the
    lowest DB ordinal) and flip every later co-winner to false. Modeled on
    ``_correct_both_winner_guess_side``: read-first / id-keyed / batched writes with
    a SET LOCAL statement_timeout so the correlated read can't bust the soft limit;
    only the is_winner flag flips (resolution_source untouched) so it's idempotent.

    Conservative extras (tighter than the base ask, gotcha #21): a candidate market
    must have NO authoritative (tier-3) winner and NO pass3_threshold winner (so a
    real settlement is never nulled and a LEGITIMATE cumulative numeric-threshold
    ladder — Over 3.5 maps AND Over 4.5 maps, both truly YES — is left untouched),
    AND at least one of its winners must parse as a DATE (so a people/team mex
    partition like "Wimbledon Winner" is never arbitrarily collapsed by ordinal —
    those are left for evidence review / authoritative re-settlement).

    Verified vs futures 37094267 (July 1/2/3/6 all won → keep only July 1).
    """
    stats = {
        "markets_collapsed": 0, "flipped": 0, "batches": 0,
        "skipped_no_date": 0, "errors": [],
    }
    try:
        # Read-side: candidate markets + their winner outcomes (id, name). The heavy
        # grouped predicate runs ONCE, bounded, not per-row under a held lock.
        rows_by_market: dict = {}
        try:
            async with get_task_session() as session:
                await session.execute(text("SET LOCAL statement_timeout = '50s'"))
                rows = await session.execute(text(r"""
                    SELECT w.market_id, w.id, w.name
                    FROM futures_outcomes w
                    WHERE w.is_winner = true
                      AND w.market_id IN (
                          SELECT fo.market_id
                          FROM futures_outcomes fo
                          JOIN futures_markets m ON fo.market_id = m.id
                          WHERE fo.is_winner = true
                            AND (m.mutually_exclusive = true
                                 OR m.name ~* '\y(by|when)\y')
                          GROUP BY fo.market_id
                          HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) > 1
                             AND SUM(CASE WHEN fo.is_winner
                                       AND fo.resolution_source = 'pass3_threshold'
                                       THEN 1 ELSE 0 END) = 0
                             AND SUM(CASE WHEN fo.is_winner
                                       AND COALESCE(fo.resolution_source, '')
                                           IN """ + AUTHORITATIVE_SOURCES_SQL + r"""
                                       THEN 1 ELSE 0 END) = 0
                      )
                    ORDER BY w.market_id, w.id
                    LIMIT 20000
                """))
                for market_id, oid, name in rows.fetchall():
                    rows_by_market.setdefault(market_id, []).append((oid, name))
        except Exception as e:
            stats["errors"].append(f"ladder_read_timeout: {str(e)[:100]}")
            logger.warning("By-when ladder read bailed (bounded): %s", e)

        # Selection: keep the earliest-date winner per market; collect loser ids.
        # A market with ZERO date-parseable winners is skipped entirely — it is not
        # a date ladder, and collapsing it by arbitrary ordinal could null a real
        # champion (the Wimbledon-partition hazard).
        loser_ids: list = []
        for outs in rows_by_market.values():
            parsed = [(oid, name, _parse_outcome_date(name or "")) for oid, name in outs]
            if not any(p[2] is not None for p in parsed):
                stats["skipped_no_date"] += 1
                continue
            ordered = sorted(
                parsed,
                key=lambda p: (0, p[2], p[0]) if p[2] is not None
                else (1, (9999, 99, 99), p[0]),
            )
            loser_ids.extend(oid for oid, _, _ in ordered[1:])
            stats["markets_collapsed"] += 1

        # Write-side: tiny id-keyed UPDATEs committed per batch (bounds the longest
        # uninterrupted op). Idempotent: an already-false row won't rematch.
        BATCH = 200
        for i in range(0, len(loser_ids), BATCH):
            chunk = loser_ids[i:i + BATCH]
            async with get_task_session() as session:
                result = await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = false, "
                        "last_updated = NOW() "
                        "WHERE id = ANY(:ids) AND is_winner = true"
                    ),
                    {"ids": chunk},
                )
                await session.commit()
                stats["flipped"] += result.rowcount
            stats["batches"] += 1
        if stats["flipped"]:
            logger.info(
                "By-when ladder collapse: nulled %d later co-winners across %d "
                "ladders (kept earliest-date winner each; %d skipped as non-date)",
                stats["flipped"], stats["markets_collapsed"], stats["skipped_no_date"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("By-when ladder collapse error: %s", e)
    return stats


async def _clear_premature_open_winners():
    """Null is_winner on non-resolved markets unless written by an authoritative source.

    ``resolution_authority`` has no market-status concept, so a heuristic/soft
    grader could stamp is_winner=true on a market Polymarket/Kalshi still has
    ``open`` (gotcha: settled means settled — a live question must not show a
    winner). This enforces ``can_write_winner``: on a market whose status is NOT in
    ('resolved','closed'), only an authoritative (tier-3) settlement may assert a
    winner; every guess-family or source-less winner is premature and cleared.

    Predicate (tight — never touches a real settlement, gotcha #21):
      - fm.status NOT IN ('resolved', 'closed')
      - fo.is_winner = true
      - fo.resolution_source IS NULL OR fo.resolution_source IN GUESS_FAMILY_SOURCES

    Authoritative/deterministic/terminal winners on open markets are LEFT (a
    date_passed or box_score winner is self-justifying) — only NULL/guess-family is
    swept. Nulls both is_winner and resolution_source. Verified vs kalshi futures
    109327 (Yes 0.94, is_winner=true, status=open).

    IT DOES NOT TOUCH ``last_updated`` (CERT-1936, #3243). That column is the
    touch stamp three surfaces now read as a PRICE OBSERVATION — the tournament
    hub grades a rendered probability from the newer of it and
    ``futures_odds_snapshots.captured_at``, the playoff grid gates liveness on
    it, and ``admin_judgments`` reads it for freshness. This sweep is the one
    settlement-family writer that targets rows which are explicitly still OPEN
    and therefore still rendered live, and it reads no venue price at all. It
    used to stamp ``last_updated = NOW()``, so every six hours it could tell the
    hub that an hours-old probability had been seen seconds ago — #3243 arriving
    from the other direction, on the rows least able to afford it. Winner
    metadata is corrected; the price clock is left where the last real price
    reading put it.
    """
    stats = {"cleared": 0, "errors": []}
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET is_winner = false,
                        resolution_source = NULL
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.status NOT IN ('resolved', 'closed')
                      AND fo.is_winner = true
                      AND (fo.resolution_source IS NULL
                           OR fo.resolution_source IN """ + GUESS_FAMILY_SOURCES_SQL + """)
                """))
            stats["cleared"] = r.rowcount
            await session.commit()
        if stats["cleared"]:
            logger.info(
                "Premature open-market winner sweep: nulled %d guess/None winners "
                "on non-resolved markets",
                stats["cleared"],
            )
    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Premature open-market winner sweep error: %s", e)
    return stats


def _first_half_period_count(sport_key: str | None) -> int | None:
    """How many LEADING `*_period_scores` entries add up to the first half.

    ``None`` = we cannot say, and the caller must refuse. #4923's rule again:
    no verdict beats a wrong one, and this is the function that decides which
    of the two a period market gets.

    ── WHY A LENGTH TEST CANNOT DO THIS (#5221) ─────────────────────────────

    The fallback below used to return ``period_scores[0]`` behind a bare
    ``len(...) >= 2`` guard, whose comment read "a finished 2-half game has >=2
    entries ([H1, H2, ...OT])". That is true of a two-half sport and false of
    every quarter-scored one, where ``[0]`` is the FIRST QUARTER. So "second
    half" was computed as *final minus Q1* — three quarters of scoring.

    Measured on production 2026-09-11, the day #5052 first reached this code:
    **1,013 legs graded, every one of them on a quarter-scored event** (950 on
    4 periods, 60 on 4+OT, 3 on 4+2OT, and **zero** on a 2-period event). Of
    the 135 whose arithmetic is fully checkable, **121 were served the wrong
    verdict**, and 121 of 121 were exactly explained by the substitution.
    Worked: San Antonio 102 – Minnesota 104, quarters [23,22,27,30]/[24,21,24,35]
    — true 2H total 116, the code's 159, and "Over 125.5 2H points" served WON.

    Length alone cannot fix it either, which is the reason this is keyed on the
    SPORT and not on ``len``: NCAA basketball plays two halves, so a game that
    went to double overtime has FOUR entries and is not a quarter game. Four
    entries is genuinely ambiguous; the sport is not.
    """
    key = (sport_key or "").lower()
    if not key:
        return None
    # Two-half sports FIRST — `basketball_ncaab` must not be read by the
    # `basketball_` prefix below.
    if key.startswith(("basketball_ncaab", "soccer_")):
        return 1
    if key.startswith(("basketball_", "americanfootball_")):
        return 2
    # Hockey (3 periods), baseball (9 innings) and everything unmapped have no
    # half this function is entitled to invent.
    return None


async def _get_halftime_score(session, event_id: int):
    """Reconstruct halftime score from scoring_plays or box_score_data period scores."""
    result = await session.execute(
        text("""
            SELECT home_score, away_score
            FROM scoring_plays
            WHERE event_id = :eid
              AND LOWER(period) = ANY(:periods)
            ORDER BY captured_at DESC
            LIMIT 1
        """),
        {"eid": event_id, "periods": list(_FIRST_HALF_PERIODS)},
    )
    row = result.first()
    if row:
        return (row.home_score, row.away_score)

    from app.models.models import Event as _Evt
    from app.models.models import Sport as _Sport

    evt_result = await session.execute(
        select(_Evt.box_score_data, _Sport.key)
        # OUTER, not inner: an event with no `sport_id` must still reach the
        # refusal below rather than vanishing from the result set entirely.
        .outerjoin(_Sport, _Sport.id == _Evt.sport_id)
        .where(_Evt.id == event_id)
    )
    box_row = evt_result.first()
    if box_row:
        box, sport_key = box_row
        if box and isinstance(box, dict):
            h_periods = box.get("home_period_scores", [])
            a_periods = box.get("away_period_scores", [])
            # #5221: how many entries make a half is a fact about the SPORT.
            # `None` here means we do not know, and not knowing is a refusal.
            n = _first_half_period_count(sport_key)
            # Still require the half to be COMPLETE (#816): a linescore that has
            # not reached the interval yet cannot answer this, and `>= n` is that
            # test said correctly for a quarter game — the old `>= 2` admitted a
            # single-quarter linescore as if it were a finished half.
            if n and len(h_periods) >= n and len(a_periods) >= n:
                try:
                    return (sum(h_periods[:n]), sum(a_periods[:n]))
                except TypeError:
                    # A malformed linescore (nulls, strings) is unusable, and
                    # summing it would raise inside a grading loop.
                    return None

    return None


_PROP_TICKER_TO_STAT = {
    "kxnbapts": "points",
    "kxnbaast": "assists",
    "kxnbareb": "rebounds",
    "kxnbablk": "blocks",
    "kxnbastl": "steals",
    "kxnba3pt": "three pointers",
    "kxnhlgoal": "goals",
    "kxnhlanygoal": "goals",
    "kxnhlast": "assists",
    "kxnhlsaves": "saves",
    "kxmlbhit": "hits",
    "kxmlbhr": "home runs",
    # #1990: KXMLBKS is a PITCHER prop, not a batter one — the series' own
    # rules say "If this pitcher does not start the game ... resolves to Fair
    # Market Price". Before the group-aware parser both quantities collapsed
    # into one "strikeouts" key, so this read whichever group ESPN happened to
    # emit last. It now names the pitching key explicitly; pointing it back at
    # bare "strikeouts" would grade every pitcher prop off a BATTER's K count.
    "kxmlbks": "pitching strikeouts",
    "kxnba2d": "double doubles",
    # #1728: KXMLBRBI is the standalone RBI series. It had no mapping at all,
    # so every one of its outcomes fell through to "cannot compute" and was
    # withheld — honest, but ungraded.
    "kxmlbrbi": "rbis",
    # #6909: football had NO entry in either table and no name-path fallback
    # either, so `_prop_stats_for_ticker` returned None for every NFL prop and
    # `_grade_settled_prop` bailed before it read a stat. Measured on
    # `/api/events/14632820/game-markets` (49ers-Rams, completed): `actual` was
    # null on 510 of 510 rows and 35 printed "Resolved · grading unavailable"
    # while that same event's `box_score_data` held the answer — Puka Nacua's
    # line says 74 receiving yards, so the withheld "80+" was always a MISS.
    #
    # THE KEY IS WHAT THE BOX SCORE CALLS IT, NOT WHAT THE SERIES CALLS IT.
    # Kalshi's Rushing Attempts series is KXNFLRSHATT; ESPN stores that quantity
    # as "carries". Mapping it to a plausible-looking "rushing attempts" would
    # have kept returning None forever and read as "still unmapped".
    "kxnflpassyds": "passing yards",
    "kxnflrshyds": "rushing yards",
    "kxnflrecyds": "receiving yards",
    "kxnflpasstds": "passing touchdowns",
    "kxnflpasscomp": "completions",
    # The DEFENSIVE key is "interceptions caught". Naming the thrown one
    # explicitly is #1990's lesson: a stat true of both sides of the ball needs
    # the side in the key, not in the caller's head.
    "kxnflpassint": "interceptions thrown",
    "kxnflrshatt": "carries",
    "kxnfllongrsh": "long rush",
    "kxnfllongrec": "long reception",
    # ⚠ PREFIX OF "kxnflrecyds" (Receiving Yards). This is exactly the #1728
    # collision, and it is safe ONLY because `_prop_stats_for_ticker` takes the
    # LONGEST matching prefix — under first-match-wins every receiving-yards
    # prop would grade off a reception COUNT. Guarded by
    # `test_kxnflrecyds_outranks_the_kxnflrec_prefix_it_extends`.
    "kxnflrec": "receptions",
    # DELIBERATELY ABSENT, and each absence is a withholding rather than a gap
    # to fill later by pattern: KXNFLPASSATT (an ESPN line has "completions",
    # no attempts key — no quantity to read), KXNFLTD (a player "Touchdowns"
    # prop does not say which of rushing/receiving/return TDs it sums), and
    # KXNFLFFPTS (fantasy points is a scoring formula, not a box-score stat —
    # #6751's venue fallback is what grades those).
}

_PROP_RE = re.compile(r"^(.+?):\s*(\d+)\+\s*$")


def _normalize_player_name(name: str) -> str:
    from app.utils.name_normalization import strip_diacritics

    n = strip_diacritics(name).lower().strip()
    n = re.sub(r"\s+(jr\.?|sr\.?|ii|iii|iv)\s*$", "", n, flags=re.IGNORECASE)
    n = n.replace(".", "").replace("'", "").replace("'", "")
    return " ".join(n.split())


_COMBO_STATS = {
    "kxnbapa": ["points", "assists"],
    "kxnbapr": ["points", "rebounds"],
    "kxnbapra": ["points", "rebounds", "assists"],
    "kxnbara": ["rebounds", "assists"],
    # NHL points = goals + assists. ESPN box scores store goals and assists
    # separately and have NO "points" field, so mapping kxnhlpts to a singular
    # "points" stat always returned 0 -> every points prop graded a loser (#937).
    "kxnhlpts": ["goals", "assists"],
    # #1728: "Hits + Runs + RBIs" is a COMPOSITE, and it had no mapping — so it
    # prefix-matched `kxmlbhr` above and published the batter's HOME RUN total
    # as its actual. A 2-hit game printed a red MISS on a prop that hit.
    "kxmlbhrr": ["hits", "runs", "rbis"],
    # #6909 second pass. Held back from the first because every verdict there
    # was hand-checked against a real box-score line and this family was not;
    # it is here now on the same evidence. Both legs are keys ESPN already
    # writes for every skill player, so this needs no new vocabulary — only
    # the composite. Kyren Williams 41 rushing + 24 receiving = 65 against a
    # 70+ rung, Christian McCaffrey 68 + 20 = 88 against 110+: both MISS, and
    # both were printing "Resolved · grading unavailable".
    "kxnflrryds": ["rushing yards", "receiving yards"],
}


def _prop_stats_for_ticker(ticker_lower: str):
    """The box-score stat key(s) a Kalshi prop ticker grades against, or None.

    ** LONGEST PREFIX WINS, NEVER FIRST. ** Both tables above are matched by
    ticker PREFIX, and some series tickers are proper prefixes of others:
    ``KXMLBHRR`` (Hits + Runs + RBIs) extends ``KXMLBHR`` (home runs), and
    ``KXNBAPRA`` (points+rebounds+assists) extends ``KXNBAPR`` (points+rebounds).
    Under first-match-wins the SHORTER key answers first and the longer series
    is graded as a different statistic entirely — that is #1728, measured on
    production as 1,890 event-linked ``KXMLBHRR`` markets whose published
    `actual` was a home-run count.

    Hand-ordering the dict literals would fix today's two collisions and
    re-break on the next series Kalshi adds, so the RULE is the fix and dict
    insertion order is deliberately NOT load-bearing. Singles are checked
    against the same best-so-far length as combos, so a combo can outrank a
    single and vice versa.
    """
    best_prefix = None
    best_stats = None
    for table, wrap in ((_PROP_TICKER_TO_STAT, lambda s: [s]),
                        (_COMBO_STATS, list)):
        for prefix, stat in table.items():
            if not ticker_lower.startswith(prefix):
                continue
            if best_prefix is None or len(prefix) > len(best_prefix):
                best_prefix, best_stats = prefix, wrap(stat)
    return best_stats


# Stats the parser writes ONLY when the player achieved them, so absence is a
# genuine ZERO rather than a failed lookup: `espn_api.py` writes "double
# doubles" only when `dd_count >= 2`. Every other stat is written for every
# player in its group, so a missing key there means the lookup failed.
_PRESENCE_FLAG_STATS = frozenset({"double doubles", "triple doubles"})


def _sum_prop_stats(player_stats: dict, stat_keys: list):
    """A prop's actual, or None when any leg is unresolvable (#1728).

    ** A MISSING KEY IS NOT A ZERO. ** The previous `get(stat, 0)` turned an
    unresolvable leg into a silent partial sum and then published a confident
    verdict off it, which is the same false-verdict class this pass exists to
    correct. A composite grades only when EVERY leg resolves; otherwise the
    caller withholds (`hit: null`), because no verdict beats a wrong one.

    The exception is real and is why this is a function and not an `all()`:
    for `_PRESENCE_FLAG_STATS` the parser omits the key precisely when the
    answer is zero, so withholding there would strip a correct "no" from every
    player who did not record a double-double.
    """
    total = 0.0
    for s in stat_keys:
        v = player_stats.get(s)
        if v is None:
            if s in _PRESENCE_FLAG_STATS:
                continue
            return None
        try:
            total += float(v)
        except (TypeError, ValueError):
            return None
    return total


async def _resolve_kalshi_player_props_from_boxscore():
    """Resolve Kalshi player prop markets from ESPN box score data.

    Single-query fetch of all markets + outcomes + box scores, then
    processes in Python. No per-market DB round-trips.
    """
    stats = {"resolved": 0, "no_player": 0, "no_parse": 0, "live_box": 0, "errors": []}

    all_prop_prefixes = list(_PROP_TICKER_TO_STAT.keys()) + list(_COMBO_STATS.keys())

    try:
        async with get_task_session() as session:
            # #899: do NOT join e.box_score_data onto every outcome row. The box
            # score JSONB (all players' stats) was re-deserialized per outcome and
            # result.all() held every copy at once → OOM on the 200MB worker child
            # (the id()-keyed cache below couldn't dedup distinct deserialized
            # objects). That OOM forced the #937 re-grade to stay scoped to
            # kxnhlpts. Fetch the SMALL outcome rows here (no JSONB), then load each
            # event's box score ONCE in bounded batches so peak memory is
            # O(batch of events), not O(all outcomes x JSONB) — letting #937 broaden
            # the re-grade beyond kxnhlpts without re-introducing the OOM.
            #
            # LAT-P154: `e.box_score_data IS NOT NULL` as an inline predicate
            # made the planner drive the whole thing off a SEQ SCAN of
            # futures_markets (917K rows / 1.6 GB) to apply the ticker LIKE —
            # 44.7 s measured on production, 11% of the `score_resolution`
            # phase. Reading the box-score event ids FIRST (7,692 of them,
            # 0.32 s) and passing them as `= ANY` turns that into a nested loop
            # on ix_futures_markets_event_id: 2.71 s, same rows. The two reads
            # are not one snapshot, so a box score written in the ~0.3 s
            # between them waits for the next cycle; the resolver runs every
            # 6 h and is idempotent, so that is a lag, not a loss.
            bs_ids_result = await session.execute(
                text("SELECT id FROM events WHERE box_score_data IS NOT NULL")
            )
            bs_event_ids = [r[0] for r in bs_ids_result.all()]
            result = await session.execute(
                text("""
                    SELECT fo.id AS outcome_id, fo.name AS outcome_name,
                           fm.external_id AS ticker, fo.is_winner AS cur_winner,
                           e.id AS event_id
                    FROM futures_outcomes fo
                    JOIN futures_markets fm ON fm.id = fo.market_id
                    JOIN events e ON e.id = fm.event_id
                    WHERE fm.status = 'resolved'
                      AND fm.event_id = ANY(:bs_event_ids)
                      AND (fo.resolution_source IS NULL
                           OR fo.resolution_source IN
                               """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                           -- #937: re-process ALL already box_score-resolved prop
                           -- outcomes (was scoped to kxnhlpts only to dodge the #899
                           -- OOM — now fixed, so the broadened set is memory-safe).
                           -- Catches the same class of historical mis-grades beyond
                           -- NHL points (reproduced under-marking: hockey ~38pp,
                           -- baseball ~21pp). Every _PROP_TICKER_TO_STAT mapping is
                           -- verified against the authoritative ESPN stat-key map
                           -- (services/espn_api.py `_GROUP_STAT_MAP`, which is
                           -- GROUP-scoped since #1990: batting hits->hits,
                           -- pitching strikeouts->pitching strikeouts, goalies
                           -- saves->saves, ...). The pre-#1990 version of this
                           -- comment cited "SO->strikeouts"; ESPN never emitted
                           -- SO for baseball, so that entry was dead the whole
                           -- time and no MLB K prop could grade. And the
                           -- write is idempotent (only flips when the box_score
                           -- verdict CHANGES, gotcha #21-safe). Re-grade reads the
                           -- event's OWN box score by player+stat — not an event
                           -- linkage, so no #942/#14 commence_time-collapse risk.
                           OR fo.resolution_source = 'box_score')
                      AND LOWER(fm.external_id) LIKE ANY(:prefixes)
                    ORDER BY e.id
                    LIMIT 50000
                """),
                {
                    "prefixes": [p + "%" for p in all_prop_prefixes],
                    "bs_event_ids": bs_event_ids,
                },
            )
            from collections import defaultdict as _defaultdict
            rows = result.all()  # small now — no box_score JSONB
            by_event: dict = _defaultdict(list)
            for row in rows:
                by_event[row.event_id].append(row)

            winner_ids = []
            loser_ids = []
            event_ids = list(by_event.keys())
            _BS_BATCH = 100  # events per box_score load — bounds peak RSS (#899)
            for _i in range(0, len(event_ids), _BS_BATCH):
                batch_ids = event_ids[_i:_i + _BS_BATCH]
                bs_result = await session.execute(
                    text("SELECT id, box_score_data FROM events WHERE id = ANY(:ids)"),
                    {"ids": batch_ids},
                )
                # parse each event's box score ONCE, keyed by event_id
                bs_map: dict = {}
                for bs_row in bs_result.all():
                    raw_bs = bs_row.box_score_data or {}
                    # #9734: a live-pass snapshot is the game mid-play. Its
                    # zeros are not results; the event waits for its final box.
                    if box_is_live_capture(raw_bs):
                        stats["live_box"] += 1
                        continue
                    raw_players = (
                        raw_bs.get("players", raw_bs)
                        if isinstance(raw_bs, dict)
                        else {}
                    )
                    bs_map[bs_row.id] = {
                        _normalize_player_name(k): v for k, v in raw_players.items()
                    }

                for ev_id in batch_ids:
                    norm_box = bs_map.get(ev_id)
                    if not norm_box:
                        continue
                    for row in by_event[ev_id]:
                        ticker_lower = (row.ticker or "").lower()

                        stat_keys = _prop_stats_for_ticker(ticker_lower)
                        if not stat_keys:
                            continue
                        stat_name = stat_keys[0] if len(stat_keys) == 1 else None

                        m = _PROP_RE.match(row.outcome_name or "")
                        if m:
                            player_name = m.group(1).strip()
                            threshold = int(m.group(2))
                        elif stat_name in ("double doubles", "triple doubles"):
                            player_name = (row.outcome_name or "").strip()
                            threshold = 1
                        else:
                            stats["no_parse"] += 1
                            continue

                        player_norm = _normalize_player_name(player_name)
                        player_stats = norm_box.get(player_norm)

                        if player_stats is None and "," in player_name:
                            parts = player_name.split(",", 1)
                            flipped_norm = _normalize_player_name(
                                f"{parts[1].strip()} {parts[0].strip()}"
                            )
                            player_stats = norm_box.get(flipped_norm)

                        if player_stats is None:
                            stats["no_player"] += 1
                            continue

                        actual = _sum_prop_stats(player_stats, stat_keys)

                        if actual is None:
                            stats["no_player"] += 1
                            continue

                        verdict = actual >= threshold
                        # Skip rows already correct (idempotent re-grade): only write
                        # when the authoritative verdict differs from the stored value
                        # — avoids re-touching already-correct box_score rows every
                        # cycle while letting a mapping fix flip mis-resolved ones.
                        if row.cur_winner is not None and bool(row.cur_winner) == verdict:
                            continue
                        if verdict:
                            winner_ids.append(row.outcome_id)
                        else:
                            loser_ids.append(row.outcome_id)

                bs_map.clear()  # release this batch's box scores before the next

            if winner_ids:
                await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = true, resolution_source = 'box_score', last_updated = NOW() WHERE id = ANY(:ids)"
                    ),
                    {"ids": winner_ids},
                )
            if loser_ids:
                await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = false, resolution_source = 'box_score', last_updated = NOW() WHERE id = ANY(:ids)"
                    ),
                    {"ids": loser_ids},
                )
            stats["resolved"] = len(winner_ids) + len(loser_ids)
            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Player prop resolution error: %s", e)

    logger.info(
        "Player prop resolution: %d resolved, %d no_player, %d no_parse, %d live_box, %d errors",
        stats["resolved"],
        stats["no_player"],
        stats["no_parse"],
        stats["live_box"],
        len(stats["errors"]),
    )
    return stats


def _box_count(player_stats: dict, key: str) -> tuple[int | None, bool]:
    """Read one box-score count as ``(count, invalid)``.

    #802: the resolver read ``player_stats.get("hits") or 0``, so an ABSENT
    count became an OBSERVED zero. The ESPN parser drops a dashed or non-finite
    stat rather than storing it (``ESPNService._parse_stat_value``), so absence
    is a real shape: ``{"hits": 1}`` graded "4+" a certain loser though the
    missing home-run count could be 1.

    ``(n, False)`` — an observed count: a finite, non-negative whole number
    (the parser stores floats, so 1.0 reads as 1).
    ``(None, False)`` — absent (missing key or ``None``): nothing observed.
    ``(None, True)`` — present but not a count (negative, fractional, bool,
    string, non-finite): the box is not trusted to bound anything.
    """
    value = player_stats.get(key)
    if value is None:
        return None, False
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, True
    if not math.isfinite(value) or value < 0 or value != int(value):
        return None, True
    return int(value), False


def _total_bases_verdict(hits: int | None, hr: int | None, threshold: int) -> bool | None:
    """Resolve a 'total bases >= threshold' outcome from hits + HR alone.

    ESPN gives hits (H) and home runs (R, a subset of hits) but not
    doubles/triples, so exact total bases is unknown. It is bounded by:
        TB_min = H + 3*R   (non-HR hits all singles)
        TB_max = 3*H + R   (non-HR hits all triples)
    Returns True (certain winner), False (certain loser), or None
    (indeterminate — leave unresolved).

    #802: ``None`` is an ABSENT count, never a zero. The verdict is the one
    every consistent completion agrees on (R is a subset of H):
        R absent  -> R in [0, H], so TB in [H, 4*H]
        H absent  -> H >= R and each HR is 4 bases, so TB >= 4*R, no ceiling
        both absent, or R > H -> None (nothing to bound, or no such line)
    """
    if hits is None and hr is None:
        return None
    if hits is None:
        return True if 4 * hr >= threshold else None
    if hr is None:
        tb_min, tb_max = hits, 4 * hits
    elif hr > hits:
        return None
    else:
        tb_min = hits + 3 * hr
        tb_max = 3 * hits + hr
    if tb_max < threshold:
        return False
    if tb_min >= threshold:
        return True
    return None


async def _resolve_kalshi_total_bases_from_boxscore():
    """Resolve Kalshi MLB total-bases (KXMLBTB) props by deterministic bounds.

    ESPN box scores give hits + home runs but NOT doubles/triples, so exact
    total bases can't be computed (#802). But total bases is bounded by what we
    DO have: with H hits and R home runs (HR are a subset of hits),

        TB_min = H + 3*R   (every non-HR hit is a single)
        TB_max = 3*H + R   (every non-HR hit is a triple)

    For a "Player: N+" outcome (TB >= N):
      * TB_max < N  -> certain LOSER  (even the best case can't reach N)
      * TB_min >= N -> certain WINNER (even the worst case reaches N)
      * otherwise   -> indeterminate, leave unresolved.

    This safely resolves the determinable fraction of the 861 KXMLBTB outcomes
    (e.g. 0-hit games are certain losers for any N>=1; multi-hit/HR games are
    certain winners for low N) without doubles/triples. Marked
    resolution_source='box_score_bound' so it's auditable as a bound, not exact.
    """
    stats = {
        "resolved": 0,
        "no_player": 0,
        "no_parse": 0,
        "indeterminate": 0,
        "incomplete_stats": 0,
        "invalid_stats": 0,
        "live_box": 0,
        "errors": [],
    }

    try:
        async with get_task_session() as session:
            # LAT-P154: same rewrite as the player-prop resolver above, and for
            # the same reason — the inline `e.box_score_data IS NOT NULL` made
            # the planner seq-scan futures_markets to apply the ticker prefix,
            # 17.9 s on production TO RETURN ZERO ROWS. Reading the box-score
            # event ids first and passing them as `= ANY` costs 0.3 s + 5.8 s.
            bs_ids_result = await session.execute(
                text("SELECT id FROM events WHERE box_score_data IS NOT NULL")
            )
            bs_event_ids = [r[0] for r in bs_ids_result.all()]
            result = await session.execute(
                text("""
                    SELECT fo.id AS outcome_id, fo.name AS outcome_name,
                           e.box_score_data
                    FROM futures_outcomes fo
                    JOIN futures_markets fm ON fm.id = fo.market_id
                    JOIN events e ON e.id = fm.event_id
                    WHERE fm.status = 'resolved'
                      AND fm.event_id = ANY(:bs_event_ids)
                      AND fo.is_winner IS NULL
                      AND LOWER(fm.external_id) LIKE 'kxmlbtb%'
                    ORDER BY fm.id
                    LIMIT 50000
                """),
                {"bs_event_ids": bs_event_ids},
            )
            rows = result.all()

            winner_ids = []
            loser_ids = []
            _bs_cache = {}
            for row in rows:
                m = _PROP_RE.match(row.outcome_name or "")
                if not m:
                    stats["no_parse"] += 1
                    continue
                player_name = m.group(1).strip()
                threshold = int(m.group(2))

                # #9734: a live-pass snapshot never grades. This pass writes
                # only `is_winner IS NULL` rows and never revisits them, so a
                # bound computed off a first-inning box would be permanent.
                if box_is_live_capture(row.box_score_data):
                    stats["live_box"] += 1
                    continue
                bs_id = id(row.box_score_data)
                if bs_id not in _bs_cache:
                    raw_bs = row.box_score_data or {}
                    raw_players = (
                        raw_bs.get("players", raw_bs)
                        if isinstance(raw_bs, dict)
                        else {}
                    )
                    _bs_cache[bs_id] = {
                        _normalize_player_name(k): v for k, v in raw_players.items()
                    }
                norm_box = _bs_cache[bs_id]

                player_norm = _normalize_player_name(player_name)
                player_stats = norm_box.get(player_norm)
                if player_stats is None and "," in player_name:
                    parts = player_name.split(",", 1)
                    player_stats = norm_box.get(
                        _normalize_player_name(f"{parts[1].strip()} {parts[0].strip()}")
                    )
                if player_stats is None:
                    stats["no_player"] += 1
                    continue

                # #802: an absent count is not an observed zero, and a value
                # that is not a count refuses the row. Refused rows stay
                # `is_winner IS NULL` and are counted, never graded.
                hits, hits_invalid = _box_count(player_stats, "hits")
                hr, hr_invalid = _box_count(player_stats, "home runs")
                if hits_invalid or hr_invalid or (
                    hits is not None and hr is not None and hr > hits
                ):
                    stats["invalid_stats"] += 1
                    continue
                verdict = _total_bases_verdict(hits, hr, threshold)

                if verdict is False:
                    loser_ids.append(row.outcome_id)
                elif verdict is True:
                    winner_ids.append(row.outcome_id)
                elif hits is None or hr is None:
                    stats["incomplete_stats"] += 1
                else:
                    stats["indeterminate"] += 1

            if winner_ids:
                await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = true, resolution_source = 'box_score_bound', last_updated = NOW() WHERE id = ANY(:ids)"
                    ),
                    {"ids": winner_ids},
                )
            if loser_ids:
                await session.execute(
                    text(
                        "UPDATE futures_outcomes SET is_winner = false, resolution_source = 'box_score_bound', last_updated = NOW() WHERE id = ANY(:ids)"
                    ),
                    {"ids": loser_ids},
                )
            stats["resolved"] = len(winner_ids) + len(loser_ids)
            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Total-bases bound resolution error: %s", e)

    logger.info(
        "Total-bases bound resolution: %d resolved, %d indeterminate, %d incomplete_stats, %d invalid_stats, %d no_player, %d no_parse, %d live_box, %d errors",
        stats["resolved"],
        stats["indeterminate"],
        stats["incomplete_stats"],
        stats["invalid_stats"],
        stats["no_player"],
        stats["no_parse"],
        stats["live_box"],
        len(stats["errors"]),
    )
    return stats


async def _resolve_kalshi_period_props():
    """Resolve Kalshi 1H/2H/quarter/F5 markets from scoring_plays data.

    Reconstructs period scores from the scoring_plays table and applies
    winner/spread/total logic for the specific period.
    """
    stats = {"resolved": 0, "no_plays": 0, "no_parse": 0, "errors": []}

    _period_map = {
        "1h": {"q1", "q2", "1q", "2q", "1st", "2nd", "1st half", "first half", "1h"},
        "2h": {
            "q3",
            "q4",
            "3q",
            "4q",
            "3rd",
            "4th",
            "2nd half",
            "second half",
            "2h",
            "ot",
        },
        "1q": {"q1", "1q", "1st"},
        "2q": {"q2", "2q", "2nd"},
        "3q": {"q3", "3q", "3rd"},
        "4q": {"q4", "4q", "4th"},
    }

    try:
        async with get_task_session() as session:
            result = await session.execute(text("""
                    SELECT fm.id AS market_id, fm.external_id AS ticker,
                           fm.name AS market_name,
                           e.id AS event_id,
                           e.home_team_name, e.away_team_name,
                           e.home_score AS final_home, e.away_score AS final_away
                    FROM futures_markets fm
                    JOIN events e ON e.id = fm.event_id
                    JOIN futures_outcomes fo ON fo.market_id = fm.id
                    WHERE fm.status = 'resolved'
                      AND e.status IN ('completed', 'closed')
                      AND e.home_score IS NOT NULL
                      AND EXISTS (SELECT 1 FROM scoring_plays sp WHERE sp.event_id = e.id)
                    GROUP BY fm.id, fm.external_id, fm.name,
                             e.id, e.home_team_name, e.away_team_name,
                             e.home_score, e.away_score
                    HAVING SUM(CASE WHEN fo.is_winner
                               AND fo.resolution_source NOT IN
                                   """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                               THEN 1 ELSE 0 END) = 0
                       AND COUNT(*) = 1
                    LIMIT 5000
                """))
            markets = result.all()

            for row in markets:
                ticker_lower = (row.ticker or "").lower()

                # Detect period from ticker
                period_key = None
                for pk in ("1h", "2h", "1q", "2q", "3q", "4q"):
                    if pk in ticker_lower:
                        period_key = pk
                        break
                if ticker_lower.startswith("kxmlbf5"):
                    period_key = "f5"

                if not period_key:
                    continue

                # Get period score from scoring_plays
                if period_key == "f5":
                    plays = await session.execute(
                        text("""
                            SELECT home_score, away_score FROM scoring_plays
                            WHERE event_id = :eid
                              AND LOWER(period) SIMILAR TO '%(inning [1-5]|top [1-5]|bot [1-5]|[1-5]th)%'
                            ORDER BY captured_at DESC LIMIT 1
                        """),
                        {"eid": row.event_id},
                    )
                else:
                    periods = _period_map.get(period_key, set())
                    if not periods:
                        continue
                    plays = await session.execute(
                        text("""
                            SELECT home_score, away_score FROM scoring_plays
                            WHERE event_id = :eid
                              AND LOWER(period) = ANY(:periods)
                            ORDER BY captured_at DESC LIMIT 1
                        """),
                        {"eid": row.event_id, "periods": list(periods)},
                    )

                play_row = plays.first()
                if not play_row:
                    stats["no_plays"] += 1
                    continue

                period_home = play_row.home_score
                period_away = play_row.away_score

                # For 2H: subtract halftime from final
                if period_key == "2h":
                    h1_plays = await _get_halftime_score(session, row.event_id)
                    if h1_plays:
                        period_home = row.final_home - h1_plays[0]
                        period_away = row.final_away - h1_plays[1]
                    else:
                        stats["no_plays"] += 1
                        continue

                # Get the outcome and parse its name
                out = await session.execute(
                    text(
                        "SELECT id, name FROM futures_outcomes WHERE market_id = :mid LIMIT 1"
                    ),
                    {"mid": row.market_id},
                )
                outcome = out.first()
                if not outcome or not outcome.name:
                    stats["no_parse"] += 1
                    continue

                # Try spread pattern
                sm = _SPREAD_RE.search(outcome.name)
                if sm:
                    team_name = sm.group(1).strip()
                    line = float(sm.group(2))
                    # #2352: this was the THIRD copy of the home-first token
                    # intersection — the one the issue did not name. It picked a
                    # side with a bare `team_tokens & home_tokens`, so every away
                    # leg of a shared-city matchup took the home margin, and it
                    # matched on raw `.lower().split()` rather than
                    # `normalize_team_name`, so it also carried the #939 accent bug
                    # ("Montréal" never token-matched the ASCII outcome name).
                    # Production damage is zero — no `scoring_plays` row has ever
                    # been written for a spread outcome (measured 2026-08-30: the
                    # source does not appear in the cohort at all) — so this is
                    # prevention, not repair. Converting it keeps one side-picker
                    # in this module instead of two.
                    from app.utils.name_normalization import normalize_team_name

                    side = _exclusive_team_side(
                        set(normalize_team_name(team_name).split()),
                        set(normalize_team_name(row.home_team_name or "").split()),
                        set(normalize_team_name(row.away_team_name or "").split()),
                    )
                    if side is None:
                        stats["no_parse"] += 1
                        continue
                    margin = (
                        period_home - period_away
                        if side == "home"
                        else period_away - period_home
                    )
                    won = margin > line
                    await session.execute(
                        text(
                            "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'scoring_plays', last_updated = NOW() WHERE id = :oid"
                        ),
                        {"won": won, "oid": outcome.id},
                    )
                    stats["resolved"] += 1
                    continue

                # Try total pattern
                tm = _TOTAL_RE.search(outcome.name)
                if tm:
                    direction = tm.group("dir").lower()
                    line = float(tm.group(2))
                    total = period_home + period_away
                    won = total > line if direction == "over" else total < line
                    await session.execute(
                        text(
                            "UPDATE futures_outcomes SET is_winner = :won, resolution_source = 'scoring_plays', last_updated = NOW() WHERE id = :oid"
                        ),
                        {"won": won, "oid": outcome.id},
                    )
                    stats["resolved"] += 1
                    continue

                stats["no_parse"] += 1

            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Period prop resolution error: %s", e)

    logger.info(
        "Period prop resolution: %d resolved, %d no_plays, %d no_parse, %d errors",
        stats["resolved"],
        stats["no_plays"],
        stats["no_parse"],
        len(stats["errors"]),
    )
    return stats


#: #13985: the DataGolf rows (`fm`) whose tournament was played in one calendar year.
#: The same three dates, in the same order, as `tasks/datagolf.py::edition_rows`.
_DATAGOLF_PLAYED_IN_SQL = """
    COALESCE(fm.commence_time, fm.resolution_date, fm.created_at) >= :year_start
    AND COALESCE(fm.commence_time, fm.resolution_date, fm.created_at) < :year_end
"""


async def _resolve_golf_from_historical_outrights():
    """Resolve DataGolf golf outcomes using historical outrights settlement data.

    Uses the DataGolf historical-odds/outrights API which returns actual
    bet outcomes (bet_outcome_numeric: 1=won, 0=lost) for each player in
    markets: win, top_5, top_10, top_20, make_cut.

    This is MORE authoritative than leaderboard inference because it uses
    the sportsbook's own settlement — no position parsing or cut-line guessing.

    Processes all tours (pga, euro, kft, liv, opp, alt), this calendar year and last.
    DataGolf reuses an event id every year, so each year's results only ever grade the
    rows that began in that year (#13985).
    """
    import asyncio
    from app.services.datagolf_api import DataGolfAPIService

    stats = {
        "events_checked": 0,
        "api_calls": 0,
        "outcomes_resolved": 0,
        "winners_set": 0,
        "losers_set": 0,
        "no_match": 0,
        "skipped_no_db_markets": 0,
        "errors": [],
    }

    # Short-circuit: check if any unresolved DataGolf outcomes exist
    async with get_task_session() as session:
        unresolved_count = await session.execute(text("""
                SELECT COUNT(*) FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                WHERE fm.source = 'datagolf'
                  AND fm.status = 'resolved'
                  AND COALESCE(fo.resolution_source, '') NOT IN
                      ('datagolf_settlement', 'api_settlement')
            """))
        if unresolved_count.scalar() == 0:
            logger.info("Golf outrights settlement: nothing to do (all resolved)")
            return stats

    service = DataGolfAPIService()
    try:
        tours = ["pga", "euro", "kft", "liv", "opp", "alt"]
        market_types = ["win", "top_5", "top_10", "top_20", "make_cut"]
        # For make_cut, also try "mc" as an alternate code
        make_cut_codes = ["make_cut", "mc"]
        # Books to try for make_cut (not all books carry all markets)
        books_to_try = ["pinnacle", "bet365", "fanduel", "betmgm"]
        this_year = datetime.now(timezone.utc).year
        years = [this_year, this_year - 1]

        for tour in tours:
            # Get event list for this tour
            event_list = await service.get_event_list(tour=tour)
            stats["api_calls"] += 1
            await asyncio.sleep(0.2)

            if not event_list:
                continue

            # Filter to relevant years
            relevant_events = []
            for ev in event_list:
                cal_year = ev.get("calendar_year") or ev.get("year")
                if cal_year and int(cal_year) in years:
                    relevant_events.append(ev)

            for event_data in relevant_events:
                event_id = str(event_data.get("event_id", ""))
                cal_year = event_data.get("calendar_year") or event_data.get("year")
                if not event_id:
                    continue

                stats["events_checked"] += 1
                year = int(cal_year)
                played_in = {
                    "year_start": datetime(year, 1, 1, tzinfo=timezone.utc),
                    "year_end": datetime(year + 1, 1, 1, tzinfo=timezone.utc),
                }

                # Check if we have DB markets for this event in this year
                async with get_task_session() as session:
                    db_check = await session.execute(
                        text(f"""
                            SELECT COUNT(*) FROM futures_markets fm
                            WHERE fm.source = 'datagolf'
                              AND (fm.external_id LIKE :plain OR fm.external_id LIKE :dated)
                              AND {_DATAGOLF_PLAYED_IN_SQL}
                              AND fm.status = 'resolved'
                        """),
                        {
                            "plain": f"{datagolf_id(tour, event_id, '')}%",
                            "dated": f"{datagolf_id(tour, event_id, '', year)}%",
                            **played_in,
                        },
                    )
                    if db_check.scalar() == 0:
                        stats["skipped_no_db_markets"] += 1
                        continue

                # Fetch outrights for each market type
                for market_type in market_types:
                    codes_to_try = (
                        make_cut_codes if market_type == "make_cut" else [market_type]
                    )

                    settlement_data = None
                    for code in codes_to_try:
                        books = books_to_try
                        for book in books:
                            rows = await service.get_historical_outrights(
                                tour=tour,
                                event_id=event_id,
                                year=year,
                                market=code,
                                book=book,
                            )
                            stats["api_calls"] += 1
                            await asyncio.sleep(0.2)

                            if rows:
                                # Filter to rows that have bet_outcome_numeric
                                settled = [
                                    r
                                    for r in rows
                                    if r.get("bet_outcome_numeric") is not None
                                    or r.get("bet_outcome") is not None
                                ]
                                if settled:
                                    settlement_data = settled
                                    break
                        if settlement_data:
                            break

                    if not settlement_data:
                        continue

                    # Build dg_id → outcome lookup
                    dg_outcomes: dict[str, bool] = {}
                    for row in settlement_data:
                        dg_id = row.get("dg_id")
                        if dg_id is None:
                            continue
                        # bet_outcome_numeric: 1=won, 0=lost
                        outcome_val = row.get("bet_outcome_numeric")
                        if outcome_val is None:
                            outcome_val = row.get("bet_outcome")
                        if outcome_val is None:
                            continue
                        try:
                            won = int(float(outcome_val)) == 1
                        except (ValueError, TypeError):
                            continue
                        dg_outcomes[str(dg_id)] = won

                    if not dg_outcomes:
                        continue

                    # Match against DB outcomes
                    async with get_task_session() as session:
                        # Load all outcomes for this market at once
                        outcomes_result = await session.execute(
                            text(f"""
                                SELECT fo.id, fo.external_id
                                FROM futures_outcomes fo
                                JOIN futures_markets fm ON fm.id = fo.market_id
                                WHERE fm.source = 'datagolf'
                                  AND fm.external_id IN (:plain, :dated)
                                  AND {_DATAGOLF_PLAYED_IN_SQL}
                                  AND fm.status = 'resolved'
                                  AND COALESCE(fo.resolution_source, '') NOT IN
                                      ('datagolf_settlement', 'api_settlement')
                            """),
                            {
                                "plain": datagolf_id(tour, event_id, market_type),
                                "dated": datagolf_id(tour, event_id, market_type, year),
                                **played_in,
                            },
                        )
                        db_outcomes = outcomes_result.all()

                        updated_any = False
                        for db_out in db_outcomes:
                            ext_id = db_out.external_id or ""
                            if not ext_id.startswith("dg_"):
                                continue
                            dg_id = ext_id[3:]

                            won = dg_outcomes.get(dg_id)
                            if won is None:
                                stats["no_match"] += 1
                                continue

                            await session.execute(
                                text("""
                                    UPDATE futures_outcomes
                                    SET is_winner = :won,
                                        resolution_source = 'datagolf_settlement',
                                        last_updated = NOW()
                                    WHERE id = :oid
                                """),
                                {"won": won, "oid": db_out.id},
                            )
                            stats["outcomes_resolved"] += 1
                            if won:
                                stats["winners_set"] += 1
                            else:
                                stats["losers_set"] += 1
                            updated_any = True

                        if updated_any:
                            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Golf outrights settlement error: %s", e)
    finally:
        await service.close()

    logger.info(
        "Golf outrights settlement: %d events checked, %d API calls, "
        "%d outcomes resolved (%d winners, %d losers), "
        "%d no_match, %d skipped, %d errors",
        stats["events_checked"],
        stats["api_calls"],
        stats["outcomes_resolved"],
        stats["winners_set"],
        stats["losers_set"],
        stats["no_match"],
        stats["skipped_no_db_markets"],
        len(stats["errors"]),
    )
    return stats


async def _backfill_datagolf_leaderboards():
    """Re-fetch full leaderboards for resolved DataGolf markets with truncated data.

    Prior to commit 137344d5, _poll_datagolf_live() truncated leaderboards to
    50 players (leaderboard[:50]). The cut line is typically ~65-70, so 20+
    players who made the cut and 50+ who missed it were never stored. This
    causes _backfill_datagolf_winners() to incorrectly infer absent players
    as losers for make_cut markets.

    This function:
    1. Finds resolved DataGolf "win" markets with leaderboards of exactly 50
       entries (the truncation signature)
    2. Re-fetches the full field from DataGolf's historical-raw-data/rounds
    3. Updates market_metadata.leaderboard on ALL market types for that event

    Only needs to run until all truncated leaderboards are fixed; after that
    it short-circuits (no API calls).
    """
    import asyncio
    import json as _json
    from app.services.datagolf_api import DataGolfAPIService

    stats = {
        "markets_checked": 0,
        "events_refetched": 0,
        "markets_updated": 0,
        "already_full": 0,
        "api_miss": 0,
        "errors": [],
    }

    try:
        async with get_task_session() as session:
            # Find "win" markets with exactly 50-entry leaderboards (truncation signature).
            # We check win markets because all market types for the same event share
            # the same leaderboard, and win markets always have the full field.
            result = await session.execute(
                text("""
                    SELECT fm.id, fm.external_id, fm.market_metadata
                    FROM futures_markets fm
                    WHERE fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fm.market_metadata IS NOT NULL
                      AND fm.external_id LIKE :win_suffix
                      AND jsonb_array_length(
                          COALESCE(fm.market_metadata->'leaderboard', '[]'::jsonb)
                      ) = 50
                """),
                {"win_suffix": "%:win"},
            )
            truncated_markets = result.all()

        if not truncated_markets:
            logger.info(
                "DataGolf leaderboard backfill: no truncated leaderboards found"
            )
            return stats

        logger.info(
            "DataGolf leaderboard backfill: %d win markets with truncated leaderboards",
            len(truncated_markets),
        )

        service = DataGolfAPIService()
        try:
            for row in truncated_markets:
                stats["markets_checked"] += 1
                ext_id = row.external_id  # "datagolf:pga:123:win"

                # Extract tour and event_id from external_id
                dg_event = parse_datagolf_id(ext_id)
                if dg_event is None:
                    stats["errors"].append(f"Bad external_id: {ext_id}")
                    continue

                # Try to determine the year from commence_time or metadata
                # DataGolf events use calendar year
                year = None
                async with get_task_session() as session:
                    ct_result = await session.execute(
                        text("""
                            SELECT EXTRACT(YEAR FROM commence_time)::int
                            FROM futures_markets
                            WHERE id = :mid AND commence_time IS NOT NULL
                        """),
                        {"mid": row.id},
                    )
                    ct_row = ct_result.first()
                    if ct_row and ct_row[0]:
                        year = ct_row[0]

                # Fetch full historical results from DataGolf API
                historical = await service.get_historical_results(
                    tour=dg_event.tour,
                    event_id=dg_event.event_id,
                    year=year,
                )

                if not historical or len(historical) <= 50:
                    stats["api_miss"] += 1
                    logger.info(
                        "DataGolf leaderboard backfill: no/insufficient historical data for %s (got %d)",
                        ext_id,
                        len(historical) if historical else 0,
                    )
                    await asyncio.sleep(0.5)
                    continue

                stats["events_refetched"] += 1

                # Build the updated leaderboard in the same format as _poll_datagolf_live
                full_leaderboard = []
                for player in historical:
                    entry = {
                        "dg_id": player.get("dg_id"),
                        "name": player.get("name", ""),
                        "position": player.get("position"),
                        "total_score": player.get("total_score"),
                    }
                    full_leaderboard.append(entry)

                # Update ALL market types for this event (win, top_5, top_10, top_20, make_cut)
                async with get_task_session() as session:
                    sibling_result = await session.execute(
                        text("""
                            SELECT id, external_id, market_metadata
                            FROM futures_markets
                            WHERE source = 'datagolf'
                              AND external_id LIKE :prefix
                              AND market_metadata IS NOT NULL
                        """),
                        {"prefix": f"{dg_event.prefix}%"},
                    )
                    siblings = sibling_result.all()

                    for sib in siblings:
                        sib_meta = dict(sib.market_metadata or {})
                        sib_meta["leaderboard"] = full_leaderboard
                        await session.execute(
                            text("""
                                UPDATE futures_markets
                                SET market_metadata = CAST(:meta AS jsonb)
                                WHERE id = :mid
                            """),
                            {"meta": _json.dumps(sib_meta), "mid": sib.id},
                        )
                        stats["markets_updated"] += 1

                    await session.commit()

                logger.info(
                    "DataGolf leaderboard backfill: updated %s with %d players (was 50)",
                    ext_id,
                    len(full_leaderboard),
                )

                await asyncio.sleep(0.5)  # Respect DataGolf rate limits

        finally:
            await service.close()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("DataGolf leaderboard backfill error: %s", e)

    logger.info(
        "DataGolf leaderboard backfill: %d checked, %d events refetched, "
        "%d markets updated, %d already_full, %d api_miss, %d errors",
        stats["markets_checked"],
        stats["events_refetched"],
        stats["markets_updated"],
        stats["already_full"],
        stats["api_miss"],
        len(stats["errors"]),
    )
    return stats


# #994 recover-first source: DNP outcomes whose player IS in the authoritative
# full field are real losses that re-enter the calibration curve (NOT in
# VOID_RESOLUTION_SOURCES). Kept distinct so the recovery is fully reversible and
# retag1 can be taught to leave it alone. is_winner is NEVER touched (gotcha #21).
DATAGOLF_PLAYED_LOST_SOURCE = "datagolf_played_lost"

#: #6211. The market_metadata keys the DataGolf participation recovery writes, and
#: the ONLY two states it may leave a market in. They are different claims and are
#: read differently by ``precompute_calibration._calibration_population_ctes``:
#: the first is evidence about the EVENT, the second is a fact about OUR RUN.
DATAGOLF_RESIDUAL_KEY = "datagolf_recovery_residual"
DATAGOLF_UNVERIFIED_KEY = "datagolf_recovery_unverified"

#: How many failed attempts before a market stops being re-asked. It stays
#: EXCLUDED either way — exhausting the budget spends no further quota, it does
#: not promote the market into the curve — so this bounds cost, not honesty.
DATAGOLF_RECOVERY_MAX_ATTEMPTS = 5

#: Minimum gap between two attempts at the same market, so one sustained outage
#: cannot burn the whole retry budget inside a single hour.
DATAGOLF_RECOVERY_COOLOFF_HOURS = 24


async def _mark_datagolf_residual(session_factory, market_id: int, reason: str) -> bool:
    """Record an EVIDENCED absence: DataGolf's index has no such event.

    Terminal — once this has written a ``_reason`` the sweep's own SELECT skips
    the market, so it is never asked again. Returns True if the market was not
    already flagged, so the caller counts a market once rather than once per
    sweep.

    #6211: the ``reason`` is not decoration, and it is written even when the
    boolean is ALREADY true. That is the legacy-flag upgrade path: the 322 flags
    the conflating writer left on production carry no reason, the sweep re-asks
    exactly those, and this call is what converts a re-confirmed one into an
    evidenced, provenance-bearing flag. Returning early on the boolean would
    leave it reasonless and re-ask it forever.
    """
    import json as _json

    async with session_factory() as session:
        meta = (await session.execute(
            text("SELECT market_metadata FROM futures_markets WHERE id = :mid"),
            {"mid": market_id},
        )).scalar()
        m = dict(meta or {})
        was_flagged = bool(m.get(DATAGOLF_RESIDUAL_KEY))
        m[DATAGOLF_RESIDUAL_KEY] = True
        m[f"{DATAGOLF_RESIDUAL_KEY}_reason"] = reason
        m[f"{DATAGOLF_RESIDUAL_KEY}_at"] = datetime.now(timezone.utc).isoformat()
        # A market that now has an answer is no longer merely unverified.
        m.pop(DATAGOLF_UNVERIFIED_KEY, None)
        await session.execute(
            text(
                "UPDATE futures_markets SET market_metadata = CAST(:meta AS jsonb) "
                "WHERE id = :mid"
            ),
            {"meta": _json.dumps(m), "mid": market_id},
        )
        await session.commit()
        return not was_flagged


async def _clear_datagolf_withholding(session_factory, market_id: int) -> bool:
    """DataGolf answered for this market, so drop every reason we withheld it.

    #6211. Returns True if anything was actually cleared. Both keys go: the
    terminal flag (which, for the 322 legacy rows, was never evidence) and the
    retryable one. Touches ``market_metadata`` only — resolutions and
    ``is_winner`` are never mutated here (gotcha #21); what changes is whether
    the published curve is allowed to see rows it already holds.
    """
    import json as _json

    async with session_factory() as session:
        meta = (await session.execute(
            text("SELECT market_metadata FROM futures_markets WHERE id = :mid"),
            {"mid": market_id},
        )).scalar()
        m = dict(meta or {})
        before = len(m)
        for key in (
            DATAGOLF_RESIDUAL_KEY,
            f"{DATAGOLF_RESIDUAL_KEY}_reason",
            f"{DATAGOLF_RESIDUAL_KEY}_at",
            DATAGOLF_UNVERIFIED_KEY,
        ):
            m.pop(key, None)
        if len(m) == before:
            return False
        await session.execute(
            text(
                "UPDATE futures_markets SET market_metadata = CAST(:meta AS jsonb) "
                "WHERE id = :mid"
            ),
            {"meta": _json.dumps(m), "mid": market_id},
        )
        await session.commit()
        return True


async def _mark_datagolf_unverified(
    session_factory, market_id: int, *, status: int | None, detail: str
) -> tuple[bool, int]:
    """Record that OUR CALL failed — never that the event does not exist.

    Returns ``(is_first_attempt, attempts)``. The attempt counter is what the
    sweep's SELECT reads to stop re-asking after
    ``DATAGOLF_RECOVERY_MAX_ATTEMPTS``; the timestamp is what spaces the retries.
    #6211: this is the state that used to be written as
    ``datagolf_recovery_residual``, i.e. as a permanent claim about the
    tournament.
    """
    import json as _json

    async with session_factory() as session:
        meta = (await session.execute(
            text("SELECT market_metadata FROM futures_markets WHERE id = :mid"),
            {"mid": market_id},
        )).scalar()
        m = dict(meta or {})
        prev = m.get(DATAGOLF_UNVERIFIED_KEY) or {}
        attempts = int(prev.get("attempts") or 0) + 1
        m[DATAGOLF_UNVERIFIED_KEY] = {
            "attempts": attempts,
            "last_status": status,
            "last_error": detail[:200],
            "at": datetime.now(timezone.utc).isoformat(),
        }
        await session.execute(
            text(
                "UPDATE futures_markets SET market_metadata = CAST(:meta AS jsonb) "
                "WHERE id = :mid"
            ),
            {"meta": _json.dumps(m), "mid": market_id},
        )
        await session.commit()
        return attempts == 1, attempts


async def _recover_datagolf_participation(limit: int = 150, deadline: float | None = None):
    """#994 recover-first: reclassify wrongly-VOIDed DataGolf losers.

    Phase 0g's retags mark every loser absent from the STORED (often partial)
    leaderboard as ``did_not_play``, which precompute VOID-excludes — but a
    partial leaderboard deletes players who PLAYED and finished low (certain
    losses), so only losers ever leave the denominator → the datagolf curve
    floats above the diagonal (survivorship; ops round-85 Q1-Q4 confirmed:
    DNP-excluded 55/66/73 vs DNP-restored 28/37/42, yet blanket-restore
    undershoots because some DNPs — e.g. Hatton at Houston — genuinely sat out).

    The authoritative fix: for each resolved DataGolf market with DNP outcomes,
    fetch the FULL field via the historical API and split the DNP cohort:
      * player's dg_id IS in the field  → played-and-lost → resolution_source =
        'datagolf_played_lost' (re-enters the curve as a real loss).
      * player's dg_id NOT in the field → true DNP/WD → stays voided.
      * DataGolf says the event is not in its historical index (404 / empty) →
        mark the whole market a recovery residual so precompute can symmetrically
        exclude it (winners AND losers), never a one-sided restore.
      * our call FAILED (refusal, transport, schema) → mark it UNVERIFIED, which
        precompute excludes just as symmetrically but which the next sweep
        RETRIES. See below.
    Bounded + resumable (Redis cursor by external_id) + quota-polite. Idempotent:
    retag1 is taught to skip 'datagolf_played_lost', so a re-run re-checks only
    the still-DNP tail. NEVER mutates is_winner (gotcha #21).

    #6211 — A FAILED CALL IS NOT AN ANSWER, AND THE FLAG MUST SAY WHICH IT WAS.
    -------------------------------------------------------------------------
    This function used to write ONE boolean, ``datagolf_recovery_residual``, from
    two completely different events: DataGolf answering "no such event", and any
    non-429 exception on our side. ``get_historical_results`` made that worse by
    folding 403 and ReadTimeout into the same ``[]`` a 404 returns, so a plan
    refusal or a slow response became a permanent claim that a tournament never
    happened — and the cursor advanced past it, so nothing ever re-checked.

    ``market_info`` drops a flagged market whole, and its comment says the
    residual "is expected to be ~0 (golf history never ages out)". Measured on
    production 2026-09-15 (``artifacts-calibration-1310/``):

        resolved DataGolf markets ................. 340
        of which flagged residual ................. 322  (94.7%)
        reaching market_info ......................  18
        priced + truth-eligible in those .......... 36, ALL winners

    and those 36 were published on /calibration as a 36.5pp accuracy figure about
    a named third-party provider, beside a 318,956-outcome Kalshi row.

    So the two states are now separate, each carrying its own provenance:

        datagolf_recovery_residual = true
            EVIDENCED absence. DataGolf's historical index has no such event.
            Terminal; never retried. Reason recorded in
            ``datagolf_recovery_residual_reason``.

        datagolf_recovery_unverified = {attempts, last_status, last_error, at}
            WE could not establish the field. Not a statement about the event.
            Retried by later sweeps up to MAX_RECOVERY_ATTEMPTS.

    BOTH are excluded from the published curve, symmetrically and whole. That is
    deliberate and is NOT a population change: a market whose field we cannot
    establish has leaderboard-graded WINNERS that are truth-eligible and an
    unknown number of real LOSERS still sitting under ``did_not_play``, so
    publishing it admits one side only — the same censoring in the other
    direction, and the defect D112 measured on the lone-claim arm. What changes
    here is that an unverified market can now become verified; before, it could
    not.
    """
    import asyncio
    from app.services.datagolf_api import DataGolfAPIService
    from app.tasks.redis_state import get_redis_client

    stats = {
        "markets_checked": 0,
        "played_lost_recovered": 0,
        "true_dnp_kept": 0,
        "residual_markets": 0,
        "api_miss": 0,
        # #6211: the retryable class, counted separately from the terminal one so
        # "we could not reach DataGolf 300 times" can never again read as
        # "DataGolf has no record of 300 tournaments".
        "unverified_markets": 0,
        "unverified_exhausted": 0,
        # #6211: markets whose withholding was LIFTED because DataGolf answered.
        # This is the number that means the ship is happening; a sweep reporting
        # healthy with this at 0 forever has recovered nothing (gotcha #53).
        "withholding_cleared": 0,
        "errors": [],
    }

    _rc = get_redis_client()
    _cursor_key = "bainluck:datagolf_recovery_cursor"
    _raw = _rc.get(_cursor_key)
    cursor = _raw.decode() if isinstance(_raw, bytes) else (_raw or "")

    try:
        async with get_task_session() as session:
            # Resolved DataGolf markets that still carry did_not_play outcomes and
            # have a parseable datagolf:<tour>:<event>:<type> external_id.
            rows = (await session.execute(
                text("""
                    SELECT fm.id, fm.external_id,
                           EXTRACT(YEAR FROM COALESCE(fm.commence_time,
                                                      fm.resolution_date))::int AS yr
                    FROM futures_markets fm
                    WHERE fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fm.external_id LIKE 'datagolf:%:%:%'
                      AND fm.external_id > :cursor
                      -- #6211: an EVIDENCED absence is terminal — skipping it
                      -- here, rather than re-asking DataGolf about an event it
                      -- has already said it does not hold, is what makes the
                      -- retry budget below affordable.
                      --
                      -- But ONLY an evidenced one. The 322 flags already on
                      -- production were written by the conflating code path,
                      -- which could not tell a 404 from a 403 or a timeout, so
                      -- they are not evidence of anything and entrenching them
                      -- would freeze the defect permanently. The new writer
                      -- always records `_reason`; a flag WITHOUT one is by
                      -- construction a legacy flag, and is re-asked exactly once
                      -- more (it then gets a reason, or joins the retryable
                      -- class). No backfill, no bulk metadata rewrite — the
                      -- absence of the provenance field IS the discriminator.
                      AND fm.market_metadata->>'datagolf_recovery_residual_reason'
                          IS NULL
                      -- #6211: the retryable class IS re-asked, but not forever
                      -- and not every sweep. A market we have failed on
                      -- MAX_RECOVERY_ATTEMPTS times stops consuming quota; one we
                      -- tried within the cool-off waits its turn. Both stay
                      -- excluded from the curve meanwhile.
                      AND COALESCE(
                          (fm.market_metadata->'datagolf_recovery_unverified'
                              ->>'attempts')::int, 0) < :max_attempts
                      AND (
                          fm.market_metadata->'datagolf_recovery_unverified'
                              ->>'at' IS NULL
                          OR (fm.market_metadata->'datagolf_recovery_unverified'
                                  ->>'at')::timestamptz
                              < NOW() - make_interval(hours => :cooloff_hours)
                      )
                      AND EXISTS (
                          SELECT 1 FROM futures_outcomes fo
                          WHERE fo.market_id = fm.id
                            AND fo.resolution_source = 'did_not_play'
                            AND fo.is_winner = false
                      )
                    ORDER BY fm.external_id
                    LIMIT :limit
                """),
                {
                    "cursor": cursor,
                    "limit": limit,
                    "max_attempts": DATAGOLF_RECOVERY_MAX_ATTEMPTS,
                    "cooloff_hours": DATAGOLF_RECOVERY_COOLOFF_HOURS,
                },
            )).all()

        if not rows:
            # Wrapped the whole cohort — restart from the head next run.
            if cursor:
                _rc.delete(_cursor_key)
                logger.info("DataGolf recovery: cursor wrapped, restarts next run")
            return stats

        service = DataGolfAPIService()
        _last_processed = cursor  # advance the cursor even past error markets
        _rate_limited = False
        try:
            for row in rows:
                if deadline is not None:
                    import time as _t
                    if _t.monotonic() >= deadline:
                        logger.info("DataGolf recovery: deadline hit after %d markets",
                                    stats["markets_checked"])
                        break
                stats["markets_checked"] += 1
                ext_id = row.external_id  # datagolf:pga:123:win
                # Advance the cursor for every outcome EXCEPT a 429 (transient) —
                # success, residual, no-match, and deterministic 400s are all
                # "handled". 429 sets this False and stops the run to resume here.
                _advance = True
                # #994: isolate each market — a single bad row (e.g. tour='alt'
                # → DataGolf 400, which get_historical_results re-raises per
                # gotcha #36) must NOT abort the batch or wedge the cursor on the
                # first bad market forever. Skip + advance.
                try:
                    # #13985: DataGolf's own event id. Asked about our dated "14-2021" it
                    # would answer "no such event", which this pass writes down for good.
                    dg_event = parse_datagolf_id(ext_id)
                    if dg_event is None:
                        continue

                    # #994: pace BEFORE every request. DataGolf caps at 45 req/min;
                    # the pacing MUST wrap error paths too — invalid-tour (400) and
                    # other raised calls skip an after-the-call sleep, so 24 rapid
                    # 400s blew the cap and tripped a 429 mid-run. Sleeping before
                    # the call paces every request regardless of outcome (1.5s =
                    # 40/min, under the cap).
                    await asyncio.sleep(1.5)
                    historical = await service.get_historical_results(
                        tour=dg_event.tour, event_id=dg_event.event_id, year=row.yr,
                    )

                    if not historical:
                        # #6211: reachable ONLY for an evidenced absence now —
                        # ``get_historical_results`` returns [] for a 404 or a 200
                        # with no rows, and RAISES for everything else, so this
                        # branch can no longer be entered by a refusal or a
                        # timeout. Terminal; symmetric-exclude.
                        stats["api_miss"] += 1
                        if await _mark_datagolf_residual(
                            get_task_session, row.id, "event_not_in_index"
                        ):
                            stats["residual_markets"] += 1
                        continue

                    played_dg_ids = [
                        str(p["dg_id"]) for p in historical if p.get("dg_id") is not None
                    ]
                    if not played_dg_ids:
                        continue

                    async with get_task_session() as session:
                        # Played-and-lost: dg_id (external_id[4:]) in the field.
                        r_played = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET resolution_source = :src
                                FROM futures_markets fm
                                WHERE fo.market_id = fm.id AND fm.id = :mid
                                  AND fo.resolution_source = 'did_not_play'
                                  AND fo.is_winner = false
                                  AND SUBSTRING(fo.external_id FROM 4) = ANY(:ids)
                            """),
                            {"src": DATAGOLF_PLAYED_LOST_SOURCE, "mid": row.id, "ids": played_dg_ids},
                        )
                        await session.commit()
                        stats["played_lost_recovered"] += r_played.rowcount
                    # #6211: DataGolf answered, so neither withholding claim
                    # holds any more. Clearing them is the whole ship — a market
                    # that keeps a stale legacy `residual` here is one
                    # `market_info` withholds FOREVER, recovered losers and all,
                    # which is the defect wearing the fix's clothes.
                    if await _clear_datagolf_withholding(get_task_session, row.id):
                        stats["withholding_cleared"] += 1
                    _advance = True  # processed cleanly → move cursor past it
                except Exception as _me:
                    _resp = getattr(_me, "response", None)
                    _status = getattr(_resp, "status_code", None)
                    if _status == 429:
                        # Rate limited — STOP the run and do NOT advance past this
                        # market, so the next run resumes here (transient; the
                        # 1.5s pacing should keep us under the cap normally).
                        stats["errors"].append(f"{ext_id}: rate_limited_429_stopping")
                        logger.warning(
                            "DataGolf recovery: 429 at %s — stopping run, will "
                            "resume here next run", ext_id,
                        )
                        _rate_limited = True
                        _advance = False  # resume at THIS market next run
                        break
                    # #6211: OUR CALL FAILED. That is a fact about this run, not
                    # about the tournament, so it may not be written as the
                    # terminal residual — the market is marked UNVERIFIED (still
                    # symmetrically excluded from the curve) and re-asked by a
                    # later sweep until the attempt budget is spent. A 400
                    # 'invalid tour' will simply exhaust its five attempts and
                    # stop; a refusal or an outage will clear on its own and the
                    # market's real losers will re-enter with its winners.
                    _detail = type(_me).__name__
                    if _resp is not None:
                        try:
                            _detail += f" {_status}: {_resp.text[:150]}"
                        except Exception:
                            pass
                    else:
                        _detail += f": {str(_me)[:150]}"
                    stats["errors"].append(f"{ext_id}: {_detail}")
                    logger.warning("DataGolf recovery: skipping %s (%s)", ext_id, _me)
                    try:
                        _first, _attempts = await _mark_datagolf_unverified(
                            get_task_session, row.id, status=_status, detail=_detail
                        )
                        if _first:
                            stats["unverified_markets"] += 1
                        if _attempts >= DATAGOLF_RECOVERY_MAX_ATTEMPTS:
                            stats["unverified_exhausted"] += 1
                    except Exception:
                        pass
                    _advance = True
                finally:
                    # Advance the resume point only when we handled this market
                    # (success or deterministic skip) — NOT on a 429 stop.
                    if _advance:
                        _last_processed = ext_id
        finally:
            await service.close()
            # Persist resume point (last market attempted, success or skip).
            if _last_processed:
                _rc.setex(_cursor_key, 86400 * 14, _last_processed)

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("DataGolf recovery error: %s", e)

    logger.info(
        "DataGolf recovery: %d markets, %d played_lost recovered, %d residual, %d api_miss",
        stats["markets_checked"], stats["played_lost_recovered"],
        stats["residual_markets"], stats["api_miss"],
    )
    return stats


async def _backfill_datagolf_winners(only_zero_winner: bool = False):
    """Resolve DataGolf placement markets from actual leaderboard results.

    DataGolf markets (make_cut, top_5, top_10, top_20, win) store model
    predictions in current_probability, NOT settlement prices. The generic
    Pass 3 (independent thresholds) incorrectly treats these as settlements.

    This function uses the leaderboard stored in market_metadata to
    determine actual placement results and set is_winner correctly.

    only_zero_winner (#1152 follow-up): when True, restrict the scan to markets
    that currently have NO winner outcome — the exact broken set a targeted
    repair needs. Scans a handful of markets instead of the full ~30K-outcome
    DataGolf population, so the admin regrade endpoint completes well under
    Heroku's 30s request limit (the endpoint previously 503'd, relying on
    incremental per-market commits across retries to make progress). The
    scheduled pipeline still calls this with the default (full) scope.
    """
    stats = {
        "markets_processed": 0,
        "winners_set": 0,
        "losers_set": 0,
        "no_leaderboard": 0,
        "errors": [],
    }

    zero_winner_filter = """
                      AND NOT EXISTS (
                          SELECT 1 FROM futures_outcomes w
                          WHERE w.market_id = fm.id AND w.is_winner = TRUE
                      )
    """ if only_zero_winner else ""

    try:
        async with get_task_session() as session:
            result = await session.execute(text(f"""
                    SELECT fm.id, fm.external_id, fm.market_metadata
                    FROM futures_markets fm
                    WHERE fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fm.market_metadata IS NOT NULL
                      {zero_winner_filter}
                """))
            markets = result.all()

            for row in markets:
                stats["markets_processed"] += 1
                # #1152: isolate + commit PER MARKET. The old single
                # end-of-loop commit meant ONE bad market anywhere in the
                # (whole-population) loop threw, hit the outer except, and
                # rolled back EVERY market's writes — so a repair run wrote
                # nothing (observed on prod 2026-07-20: 20 zero-winner golf
                # markets, champion Ryan Fox still graded all_losers after an
                # --apply). Per-market try/except + commit keeps the healthy
                # siblings (gotcha #42). Row objects are already-materialized
                # scalars, so iterating them after a rollback is safe.
                try:
                    metadata = row.market_metadata or {}
                    leaderboard = metadata.get("leaderboard")
                    if not leaderboard:
                        stats["no_leaderboard"] += 1
                        continue

                    # Determine market type from external_id: "datagolf:pga:123:win"
                    market_type = row.external_id.rsplit(":", 1)[-1]

                    # Build dg_id → position lookup from leaderboard
                    pos_by_dg = {}
                    for entry in leaderboard:
                        dg_id = entry.get("dg_id")
                        pos_raw = entry.get("position")
                        if dg_id is not None and pos_raw is not None:
                            pos_by_dg[str(dg_id)] = str(pos_raw)

                    # Get all outcomes for this market
                    outcomes = await session.execute(
                        text("""
                            SELECT id, external_id FROM futures_outcomes
                            WHERE market_id = :mid
                        """),
                        {"mid": row.id},
                    )

                    # Anyone NOT in a COMPLETE leaderboard was never in the field
                    # and is definitively a loser for win/top_N markets.
                    #
                    # For make_cut: only infer absent = missed-cut when the
                    # leaderboard is large enough to contain the full field
                    # (typically 120-160 players). Truncated leaderboards
                    # (e.g., 50 entries from the old polling code) omit
                    # players ranked 51+ who actually MADE the cut, so
                    # can_infer_absent would mark them as losers incorrectly.
                    # The 100-player threshold safely distinguishes full
                    # fields from truncated snapshots.
                    leaderboard_size = len(leaderboard)
                    if market_type == "make_cut":
                        can_infer_absent = leaderboard_size >= 100
                    else:
                        can_infer_absent = market_type in (
                            "win",
                            "top_5",
                            "top_10",
                            "top_20",
                        )

                    for out_row in outcomes.all():
                        ext = out_row.external_id or ""
                        if not ext.startswith("dg_"):
                            continue
                        dg_id = ext[3:]

                        pos_str = pos_by_dg.get(dg_id)
                        res_source = "leaderboard"
                        if pos_str is None:
                            if can_infer_absent:
                                won = False
                                res_source = "did_not_play"
                            else:
                                continue
                        else:
                            upper = pos_str.strip().upper()
                            if upper in ("WD", "DNS", "W/D"):
                                res_source = "withdrew"
                            won = _datagolf_check_placement(pos_str, market_type)
                        if won is None:
                            continue

                        await session.execute(
                            text("""
                                UPDATE futures_outcomes SET is_winner = :won, resolution_source = :src, last_updated = NOW()
                                WHERE id = :oid
                            """),
                            {"won": won, "src": res_source, "oid": out_row.id},
                        )
                        if won:
                            stats["winners_set"] += 1
                        else:
                            stats["losers_set"] += 1

                    await session.commit()
                except Exception as market_err:
                    await session.rollback()
                    stats["errors"].append(f"market {row.id}: {market_err}")
                    logger.warning(
                        "DataGolf winner backfill: market %s (%s) failed, "
                        "skipping: %s",
                        row.id,
                        getattr(row, "external_id", "?"),
                        market_err,
                    )
                    continue

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("DataGolf winner backfill error: %s", e)

    logger.info(
        "DataGolf winner backfill: %d markets, %d winners, %d losers, "
        "%d no_leaderboard, %d errors",
        stats["markets_processed"],
        stats["winners_set"],
        stats["losers_set"],
        stats["no_leaderboard"],
        len(stats["errors"]),
    )
    return stats


def _datagolf_check_placement(pos_str: str, market_type: str) -> bool | None:
    """Determine if a player achieved the placement based on leaderboard position."""
    pos_str = pos_str.strip()

    # Non-numeric positions: CUT, MC, WD, DQ, DNS
    cut_statuses = {"CUT", "MC", "MDF", "WD", "DQ", "DNS", "W/D"}
    if pos_str.upper() in cut_statuses:
        if market_type == "make_cut":
            return False
        # For win/top_N, a cut player definitely didn't place
        return False

    # Parse numeric position — handle ties like "T5", "T12"
    numeric_str = pos_str.upper().lstrip("T")
    try:
        pos = int(numeric_str)
    except ValueError:
        return None  # Can't parse position

    thresholds = {"win": 1, "top_5": 5, "top_10": 10, "top_20": 20}
    threshold = thresholds.get(market_type)
    if threshold is not None:
        return pos <= threshold

    if market_type == "make_cut":
        return True  # Has a numeric position = made the cut

    return None


async def _backfill_from_current_probability():
    """Set is_winner from current_probability for ALL sources.

    Three passes:
    1. Clean resolution: all outcomes at >=0.95 or <=0.05 (existing logic)
    2. Mutually-exclusive markets: probability sum near 1.0, max-prob outcome wins
    3. Independent thresholds: probability sum >> 1.0, each outcome > 0.50 wins
    """
    stats = {
        "clean_winners": 0,
        "clean_losers": 0,
        "mutex_winners": 0,
        "mutex_losers": 0,
        "threshold_winners": 0,
        "threshold_losers": 0,
        "all_losers_set": 0,
        "single_winners": 0,
        "single_losers": 0,
        # Q487 / CERT-639: rows un-crowned by Pass 0 so Pass 1 can re-grade them.
        "dup_leg_ungraded": 0,
        "dup_leg_markets": 0,
        "errors": [],
    }

    try:
        async with get_task_session() as session:
            # ── Pass 0 (Q487, repairs CERT-639's BLOCK) ───────────────────────
            # The forward filters below stop NEW duplicate-leg crownings. They do
            # nothing for the 235 rows across 217 markets already crowned, and
            # those do NOT self-heal: once every row on the market reads
            # `clean_resolution`/`api_settlement`, `_backfill_polymarket_winners`'
            # "stuck" query skips it (:4923 wants a source OUTSIDE that pair) and
            # its >1-winner escape hatch does not fire either, because a
            # contaminated field has exactly ONE winner. So a user keeps seeing
            # "No" win a 25-city market forever. CERT-639 was right to block on it.
            #
            # Un-grade the contaminated markets so Pass 1, immediately below and
            # in this same run, re-grades them from the now-filtered field. That
            # in-process re-resolve is what satisfies gotcha #21 — never bulk-reset
            # `is_winner` without an immediate re-resolve source. It is NOT staged
            # as a separate reset.
            #
            # 🔴 It does NOT flip the contaminants to `false`. That would assert
            # the real candidates lost, which is the same invention inverted. It
            # returns the market to ungraded and lets the ordinary grader speak.
            #
            # Only OVERWRITABLE rows are cleared, so an authoritative grade
            # (leaderboard / game_score / datagolf) on the same market survives.
            #
            # Idempotent and self-limiting: after Pass 1 re-grades, the leg rows
            # stay NULL (Pass 1's UPDATE excludes them), so the next run finds
            # nothing. No flapping.
            repair = await session.execute(text("""
                    WITH contaminated AS (
                        SELECT DISTINCT fo.market_id
                        FROM futures_outcomes fo
                        JOIN futures_markets fm ON fm.id = fo.market_id
                        WHERE fm.source = 'polymarket'
                          AND fo.is_winner IS TRUE
                          AND """ + IS_DUPLICATE_CONDITION_LEG_SQL + """
                    )
                    UPDATE futures_outcomes fo
                    SET is_winner = NULL,
                        resolution_source = NULL,
                        last_updated = NOW()
                    FROM contaminated c
                    WHERE fo.market_id = c.market_id
                      AND (
                          -- ARM A — THE LEG ITSELF, UNCONDITIONALLY, whatever
                          -- wrote it. Repairs CERT-640: gating this on
                          -- OVERWRITABLE left 6 measured rows crowned
                          -- (`clob_authoritative` 2, `api_settlement` 1,
                          -- NULL 3 — none of them overwritable), so the exact
                          -- user-visible "No" winners survived the fix meant to
                          -- remove them.
                          --
                          -- The principle the first cut got wrong: OVERWRITABLE
                          -- protects *legitimate grades*, and a duplicate
                          -- condition leg's grade is NEVER legitimate. It is the
                          -- negation of a sibling candidate, not a candidate —
                          -- no source's authority can make it one. An
                          -- authoritative writer that crowned it was itself
                          -- misled by the unscoped `external_id` write this
                          -- queue fixes upstream.
                          """ + IS_DUPLICATE_CONDITION_LEG_SQL + """

                          -- ARM B — its SIBLINGS, only where the grade is
                          -- price-derived or a guess. A real authoritative grade
                          -- (leaderboard / game_score / datagolf / a genuine
                          -- settlement on a real candidate) survives untouched.
                          OR COALESCE(fo.resolution_source, '') IN
                             """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                      )
                    RETURNING fo.market_id, """ + IS_DUPLICATE_CONDITION_LEG_SQL + """
                """))
            _repaired = repair.all()
            stats["dup_leg_ungraded"] = len(_repaired)
            stats["dup_leg_markets"] = len({r[0] for r in _repaired})
            # Split so a run that clears only siblings cannot report the same as
            # one that actually un-crowned the legs — the legs ARE the ship.
            stats["dup_leg_crowns_cleared"] = sum(1 for r in _repaired if r[1])
            if _repaired:
                logger.info(
                    "Q487 Pass 0: un-graded %d rows (%d of them duplicate legs) "
                    "across %d contaminated markets; Pass 1 re-grades now",
                    stats["dup_leg_ungraded"], stats["dup_leg_crowns_cleared"],
                    stats["dup_leg_markets"],
                )
            await session.commit()

            # Pass 1: Clean resolution (all at 0 or 1)
            result = await session.execute(text("""
                    WITH cleanly_resolved AS (
                        SELECT fm.id AS market_id
                        FROM futures_markets fm
                        JOIN futures_outcomes fo ON fo.market_id = fm.id
                        WHERE fm.status = 'resolved'
                          -- Q487: a duplicate condition leg must not supply the
                          -- terminality that makes this field look cleanly
                          -- resolved. Measured specimen 59835854: without the
                          -- contaminant every remaining row is <= 0.05, so there
                          -- is nothing to crown — which is the honest answer.
                          AND """ + DUPLICATE_CONDITION_LEG_SQL + """
                        GROUP BY fm.id, fm.mutually_exclusive
                        HAVING SUM(CASE WHEN fo.is_winner
                                   AND fo.resolution_source NOT IN
                                       """ + OVERWRITABLE_WINNER_SOURCES_SQL + """
                                   THEN 1 ELSE 0 END) = 0
                           AND COUNT(*) FILTER (
                               WHERE fo.current_probability >= 0.95
                                  OR fo.current_probability <= 0.05
                           ) = COUNT(*)
                           AND COUNT(*) >= 1
                           -- CAL-P006 (#1527): never price-crown a single-winner
                           -- partition that has >1 near-certain leg. The sibling
                           -- grader (_backfill_polymarket_winners) grew exactly
                           -- this guard for the Women's Wimbledon two-winner bug
                           -- (Queue #167/#999); THIS pass never did, and it runs
                           -- over ALL sources — so the whole class walked through
                           -- here instead. 214+ soccer 1X2 markets ended with
                           -- Home, Away AND Draw all is_winner=true at 1.00,
                           -- filing one perfectly-confident wrong forecast per leg
                           -- into the curve. Deferred to authoritative settlement
                           -- rather than guessed from an impossible field.
                           AND """ + INCOHERENT_FIELD_HAVING_SQL + """
                    )
                    UPDATE futures_outcomes fo
                    SET is_winner = (fo.current_probability >= 0.95),
                        resolution_source = 'clean_resolution',
                        last_updated = NOW()
                    FROM cleanly_resolved cr
                    WHERE fo.market_id = cr.market_id
                      AND fo.current_probability IS NOT NULL
                      -- Q487: ...and must not RECEIVE the stamp. Both halves are
                      -- needed: excluding it from the CTE only stops it
                      -- justifying the grade, not being crowned by it.
                      AND """ + DUPLICATE_CONDITION_LEG_SQL + """
                      -- #8132: the same shape of hole, one tier up. A
                      -- near-certain CLOSING PRICE is not a settlement, so it
                      -- may not overwrite the venue's own result or the #1852
                      -- retraction. This pass runs over ALL sources, so it is
                      -- the widest reach of the three crowners.
                      AND COALESCE(fo.resolution_source, '') NOT IN """ + PRICE_CROWN_PROTECTED_SOURCES_SQL + """
                    RETURNING fo.is_winner
                """))
            rows = result.all()
            stats["clean_winners"] = sum(1 for r in rows if r[0])
            stats["clean_losers"] = sum(1 for r in rows if not r[0])
            await session.commit()

            # Passes 2-3 DISABLED — guessing from midrange current_probability
            # has a ~19% error rate (3,865 Kalshi + 2,205 Polymarket wrong
            # winners as of June 4). Wrong guesses actively corrupt calibration.
            # Markets without authoritative settlement data stay unresolved
            # (is_winner=NULL) and are excluded from calibration, which is
            # better than including wrong data. See #754.

            # Pass 4: All-losers markets — every outcome at <= 0.10
            # The winning outcome isn't in our DB; mark existing as losers
            result4 = await session.execute(text("""
                    WITH all_loser_markets AS (
                        SELECT fm.id AS market_id
                        FROM futures_markets fm
                        JOIN futures_outcomes fo ON fo.market_id = fm.id
                        -- #1152: DataGolf winner/top-N markets have their own
                        -- authoritative leaderboard resolver
                        -- (_backfill_datagolf_winners). Their stored
                        -- current_probability is a stale pre-win model
                        -- prediction (the champion sits at <1% even after
                        -- winning), so this heuristic would grade the entire
                        -- field — including the champion — as losers. Never let
                        -- the all_losers guess touch DataGolf; the leaderboard
                        -- resolver (run just above, and in the Phase-0g tail)
                        -- owns golf grading.
                        WHERE fm.status = 'resolved'
                          AND fm.source != 'datagolf'
                          AND fo.current_probability IS NOT NULL
                        GROUP BY fm.id
                        HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                           AND MAX(fo.current_probability) <= 0.10
                           AND COUNT(*) >= 1
                        LIMIT 50000
                    )
                    UPDATE futures_outcomes fo
                    SET is_winner = false,
                        resolution_source = 'all_losers',
                        last_updated = NOW()
                    FROM all_loser_markets al
                    WHERE fo.market_id = al.market_id
                    RETURNING 1
                """))
            stats["all_losers_set"] = result4.rowcount
            await session.commit()

            # Passes 5-7 DISABLED — same reason as Passes 2-3. See #754.

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Current-probability winner backfill error: %s", e)

    total_w = stats["clean_winners"]
    total_l = stats["clean_losers"] + stats["all_losers_set"]
    logger.info(
        "Current-probability winner backfill: %d winners (clean=%d), "
        "%d losers (clean=%d, all_losers=%d), %d errors",
        total_w,
        stats["clean_winners"],
        total_l,
        stats["clean_losers"],
        stats["all_losers_set"],
        len(stats["errors"]),
    )
    return stats


async def _backfill_polymarket_group_ids():
    """Set group_id on Polymarket markets from metadata or external_id.

    Uses data already in the DB — no API calls. Only sets group_id where
    currently NULL. Sub-markets already have group_id from insertion
    (group_type='polymarket_sub_market'), so this only affects parent markets.
    """
    stats = {"updated": 0, "errors": []}

    try:
        async with get_task_session() as session:
            result = await session.execute(text("""
                    UPDATE futures_markets
                    SET group_id = 'polymarket:' || COALESCE(
                        market_metadata->>'polymarket_event_id',
                        external_id
                    )
                    WHERE source = 'polymarket'
                      AND group_id IS NULL
                """))
            stats["updated"] = result.rowcount
            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Polymarket group_id backfill error: %s", e)

    logger.info(
        "Polymarket group_id backfill: %d markets updated, %d errors",
        stats["updated"],
        len(stats["errors"]),
    )
    return stats


async def _backfill_kalshi_group_ids():
    """Set group_id on Kalshi markets from external_id (= event_ticker)."""
    stats = {"updated": 0, "errors": []}

    try:
        async with get_task_session() as session:
            result = await session.execute(text("""
                    UPDATE futures_markets
                    SET group_id = 'kalshi:' || external_id
                    WHERE source = 'kalshi'
                      AND group_id IS NULL
                """))
            stats["updated"] = result.rowcount
            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Kalshi group_id backfill error: %s", e)

    logger.info(
        "Kalshi group_id backfill: %d markets updated, %d errors",
        stats["updated"],
        len(stats["errors"]),
    )
    return stats


async def _null_untradeable_openings():
    """Null out opening_probability AND calibration_probability on outcomes
    with insufficient trading activity.

    Three passes:
    - Pass 1: outcomes with ZERO snapshots (never tracked)
    - Pass 2: outcomes with ≤ 2 snapshots where calibration_probability
      still equals opening_probability (briefly polled but no real price
      discovery)
    - Pass 3: outcomes with ≤ 5 snapshots where price never moved more
      than 2pp from opening (polled but no meaningful price discovery —
      catches Kalshi economics/weather with thin trading)

    Setting opening_probability to NULL excludes from calibration via the
    existing IS NOT NULL filter. Also nulls calibration_probability to
    prevent stale values from a prior backfill run.
    """
    stats = {
        "nulled_zero_snap": 0,
        "nulled_low_snap": 0,
        "nulled_no_movement": 0,
        "errors": [],
    }

    try:
        async with get_task_session() as session:
            result = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET opening_probability = NULL
                    WHERE fo.opening_probability IS NOT NULL
                      AND NOT EXISTS (
                          SELECT 1 FROM futures_odds_snapshots fos
                          WHERE fos.outcome_id = fo.id
                      )
                      AND fo.id IN (
                          SELECT fo2.id
                          FROM futures_outcomes fo2
                          JOIN futures_markets fm ON fm.id = fo2.market_id
                          WHERE fm.status = 'resolved'
                            AND fo2.opening_probability IS NOT NULL
                          LIMIT 100000
                      )
                """))
            stats["nulled_zero_snap"] = result.rowcount

            result2 = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET opening_probability = NULL
                    WHERE fo.opening_probability IS NOT NULL
                      AND fo.calibration_probability IS NOT NULL
                      AND fo.calibration_probability = fo.opening_probability
                      AND (
                          SELECT COUNT(*) FROM futures_odds_snapshots fos
                          WHERE fos.outcome_id = fo.id
                      ) <= 2
                      AND fo.id IN (
                          SELECT fo2.id
                          FROM futures_outcomes fo2
                          JOIN futures_markets fm ON fm.id = fo2.market_id
                          WHERE fm.status = 'resolved'
                            AND fo2.opening_probability IS NOT NULL
                            AND fo2.calibration_probability IS NOT NULL
                            AND fo2.calibration_probability = fo2.opening_probability
                          LIMIT 50000
                      )
                """))
            stats["nulled_low_snap"] = result2.rowcount

            # Pass 3: outcomes with ≤5 snapshots where max-min spread < 2pp
            result3 = await session.execute(text("""
                    WITH candidates AS (
                        SELECT fo.id
                        FROM futures_outcomes fo
                        JOIN futures_markets fm ON fm.id = fo.market_id
                        WHERE fm.status = 'resolved'
                          AND fo.opening_probability IS NOT NULL
                          AND fo.calibration_probability IS NOT NULL
                          AND fo.calibration_probability = fo.opening_probability
                        LIMIT 50000
                    ),
                    snap_stats AS (
                        SELECT c.id AS outcome_id,
                               COUNT(*) AS snap_count,
                               MAX(fos.probability) - MIN(fos.probability) AS price_spread
                        FROM candidates c
                        JOIN futures_odds_snapshots fos ON fos.outcome_id = c.id
                        GROUP BY c.id
                        HAVING COUNT(*) <= 5
                           AND MAX(fos.probability) - MIN(fos.probability) < 0.02
                    )
                    UPDATE futures_outcomes fo
                    SET opening_probability = NULL
                    FROM snap_stats ss
                    WHERE fo.id = ss.outcome_id
                """))
            stats["nulled_no_movement"] = result3.rowcount

            # Pass 4a: outcomes in tournament WINNER markets (50+) with high opening
            result4a = await session.execute(text("""
                    WITH big_winner_markets AS (
                        SELECT fm.id AS market_id
                        FROM futures_markets fm
                        JOIN futures_outcomes fo ON fo.market_id = fm.id
                        WHERE fm.status = 'resolved'
                          AND LOWER(fm.name) NOT LIKE '%cut%'
                          AND LOWER(fm.name) NOT LIKE '%top 5%'
                          AND LOWER(fm.name) NOT LIKE '%top 10%'
                          AND LOWER(fm.name) NOT LIKE '%top 20%'
                        GROUP BY fm.id
                        HAVING COUNT(*) >= 50
                    )
                    UPDATE futures_outcomes fo
                    SET opening_probability = NULL
                    FROM big_winner_markets bm
                    WHERE fo.market_id = bm.market_id
                      AND fo.opening_probability > 0.50
                """))

            # Pass 4b: outcomes with very few snapshots AND high opening.
            # These are ask-price corruptions: yes_ask=0.99 stored as opening
            # on illiquid markets. Real predictions have multiple snapshots
            # from repeated polling. "LeBron: 8+ points" at 95% with 20
            # snapshots is legitimate; "Dort: 6+ assists" at 99% with 1
            # snapshot is the ask price.
            result4b = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET opening_probability = NULL
                    WHERE fo.id IN (
                        SELECT fo2.id
                        FROM futures_outcomes fo2
                        JOIN futures_markets fm ON fm.id = fo2.market_id
                        WHERE fm.status = 'resolved'
                          AND fo2.opening_probability >= 0.90
                          AND (SELECT COUNT(*) FROM futures_odds_snapshots fos
                               WHERE fos.outcome_id = fo2.id) <= 2
                        LIMIT 100000
                    )
                """))
            stats["nulled_ask_price"] = (result4a.rowcount or 0) + (
                result4b.rowcount or 0
            )

            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Null untradeable openings error: %s", e)

    logger.info(
        "Null untradeable openings: %d zero-snap, %d low-snap, %d no-movement, "
        "%d ask-price, %d errors",
        stats["nulled_zero_snap"],
        stats["nulled_low_snap"],
        stats["nulled_no_movement"],
        stats.get("nulled_ask_price", 0),
        len(stats["errors"]),
    )
    return stats


async def _backfill_polymarket_group_ids_from_api():
    """Fetch resolved Polymarket events from Gamma API to fix group_id.

    For events with 2+ markets, sets the same group_id on all matching
    FuturesMarket rows. This catches multi-outcome events where each
    candidate is a separate Polymarket event that our DB-only backfill
    can't group.

    Short-circuits if no null group_ids remain (fast DB check).
    """
    import asyncio
    from app.services.polymarket_api import PolymarketAPIService

    stats = {
        "events_fetched": 0,
        "events_with_markets": 0,
        "markets_updated": 0,
        "zero_update_pages": 0,
        "errors": [],
    }

    # Fast short-circuit: skip API pagination if no null group_ids
    async with get_task_session() as session:
        null_count = await session.execute(text("""
                SELECT COUNT(*) FROM futures_markets
                WHERE source = 'polymarket' AND status = 'resolved' AND group_id IS NULL
            """))
        if null_count.scalar() == 0:
            logger.info("Polymarket API group_id backfill: skipped (0 null group_ids)")
            stats["markets_updated"] = -1
            return stats

    service = PolymarketAPIService()
    try:
        offset = 0
        max_events = 200000

        while stats["events_fetched"] < max_events:
            try:
                events_data = await service.get_events(
                    active=False,
                    closed=True,
                    limit=100,
                    offset=offset,
                )
            except Exception as e:
                stats["errors"].append(f"API page {offset}: {e}")
                break

            if not events_data:
                break

            stats["events_fetched"] += len(events_data)

            page_updates = 0
            async with get_task_session() as session:
                for event_data in events_data:
                    event_id = str(event_data.get("id", ""))
                    markets = event_data.get("markets") or []

                    if not event_id or len(markets) < 2:
                        continue

                    stats["events_with_markets"] += 1
                    group_id = f"polymarket:{event_id}"

                    match_ids = [event_id]
                    for m in markets:
                        cid = m.get("conditionId") or m.get("condition_id")
                        if cid:
                            match_ids.append(str(cid))

                    result = await session.execute(
                        text("""
                            UPDATE futures_markets
                            SET group_id = :group_id
                            WHERE source = 'polymarket'
                              AND external_id = ANY(:ids)
                              AND (group_id IS NULL OR group_id != :group_id)
                        """),
                        {"group_id": group_id, "ids": match_ids},
                    )
                    page_updates += result.rowcount
                    stats["markets_updated"] += result.rowcount

                await session.commit()

            offset += len(events_data)
            if len(events_data) < 100:
                break

            if page_updates == 0:
                stats["zero_update_pages"] += 1
                if stats["zero_update_pages"] >= 50:
                    break
            else:
                stats["zero_update_pages"] = 0

            await asyncio.sleep(0.3)

    except Exception as e:
        stats["errors"].append(f"Top-level: {e}")
        logger.error("Polymarket API group_id backfill error: %s", e)
    finally:
        await service.close()

    logger.info(
        "Polymarket API group_id backfill: %d events fetched, %d with 2+ markets, "
        "%d markets updated, %d errors",
        stats["events_fetched"],
        stats["events_with_markets"],
        stats["markets_updated"],
        len(stats["errors"]),
    )
    return stats


def _effective_stop_at(
    t0: float, max_runtime: float, deadline: float | None
) -> float:
    """The earlier of a self-relative budget and an absolute caller deadline.

    A module-level function rather than two lines inside the closure so the
    arithmetic that caused five consecutive SoftTimeLimitExceeded can be tested
    without standing up Redis, a DB session and the Gamma client. The defect was
    never in the loops — it was here, in which zero the budget is measured from.
    """
    stop_at = t0 + max_runtime
    if deadline is not None:
        stop_at = min(stop_at, deadline)
    return stop_at


def _next_gamma_cursor_decision(selected_ids, completed_ids, limit):
    """Decide how the Gamma winner-recovery cursor advances. Returns
    ``(op, value)`` where ``op`` is ``"set"`` (value = new cursor), ``"delete"``
    (wraparound to the oldest id), or ``"noop"`` (nothing was selected).

    CAL-P086A, closing `C-WINNER-WRITER-1`'s [P0]. The cursor used to be written
    from ``max(row.id for row in markets)`` BEFORE the first API call, so the
    task skipped every row it selected but did not finish — which is every row,
    on any run that tripped the throttle circuit-breaker, hit the caller's
    deadline, or died. Selection capacity is not completed work (gotcha #36).

    This is `clob_resolve._next_cursor_decision` (#989 item 1), transposed. That
    rail drains DESCENDING with ``id < cursor``, so it holds just ABOVE its
    highest failure; this one drains ASCENDING with ``fm.id > :last_id``, so it
    holds just BELOW its LOWEST deferred id. Re-doing the completed rows beneath
    that point is free: every write is guarded by
    ``resolution_source NOT IN (authoritative)``.

    ``completed_ids`` means CLASSIFIED, not graded — a genuine 404, a
    not-settled price envelope and a row handed to the CLOB rail's registered
    owner are all finished work as far as this rail is concerned. A transient
    (429, transport, timeout) and a row the run never reached are not.

    Never wraps while anything is deferred: a wrap declares the backlog drained,
    and a run holding a row it failed to check has not drained anything.
    """
    selected = set(selected_ids)
    if not selected:
        return ("noop", None)
    deferred = selected - set(completed_ids)
    if deferred:
        # Hold immediately below the lowest unfinished row so the next
        # `fm.id > :last_id` re-selects it. Every selected id exceeds the
        # previous cursor, so this can stall but can never rewind.
        return ("set", min(deferred) - 1)
    if len(selected) < limit:
        # A clean, short page: fully drained, so start again from the oldest.
        return ("delete", None)
    return ("set", max(selected))


async def _mint_missing_champion_leg(
    session,
    *,
    market_id: int,
    condition_id: str,
    venue_closed,
    price: float | None,
    group_item_title: str | None,
    question: str | None,
) -> str:
    """Store the champion of a settled field we never ingested (#6110).

    THE ONE LEG NO RAIL CAN RECOVER. Phase B below grades a negRisk parent by
    walking the venue's sub-markets and ``UPDATE``-ing our outcome with the
    matching ``condition_id``. A leg we never stored matches nothing, so the
    update reports zero rows and the loop moves on — and the leg that can be
    missing is precisely the winner, because the ingest filter mistook a settled
    champion (``closed``, ``outcomePrices ["1","0"]``, never traded) for one of
    Polymarket's reserved slots, which look byte-identical (#6110 stops that
    forward; this is the half that repairs what it already cost us).

    Polymarket's Vuelta a España 2026 field is the specimen: 30 riders stored,
    every one correctly a loser, no champion, and a hero that therefore fell
    back to the top probability and crowned "Tadej Pogacar" over a first row
    reading "Tadej Pogacar · Lost". ``all_losers`` had already said so in the
    column — "the winning outcome isn't in our DB" — and no rail could act on
    it, because ``clob_resolve``, ``_sync_polymarket_resolved_status`` and this
    one all re-grade rows that exist.

    IT MINTS ONLY A LEG THE VENUE HAS CLOSED. ``venue_closed`` is Gamma's own
    per-leg flag, passed through raw. Neither of the two conditions that get us
    into this branch is evidence of settlement: the ``is_winner`` test above is
    a price test (``>= 0.90``) and prices on an OPEN leg are quotes, while the
    selection above that is our own ``futures_markets.status = 'resolved'``,
    which can be written from an elapsed resolution date with no winner behind
    it. Without the flag this rail crowns a runaway favourite mid-event — the
    #6110 defect inverted, and the CERT-2893 counterexample that sent the first
    version of this function back.

    THE DECISION IS NOT HERE. :func:`app.utils.polymarket_champion_mint.mint_verdict`
    holds it, pure and without a session, and every refusal it can return is
    documented there. This function does the two things that need a database:
    read the market's shape, and write the row. A verdict string comes back
    either way, so a run that mints nothing says WHICH refusal it hit rather
    than reporting a silent zero (gotcha #53).

    The write is a settlement write and it asks the shared clause for its price
    (#5246, ``settled_price_values``): the grade, the terminal price and the
    change stamp land in one statement, so a champion cannot be stored holding a
    price nobody can ever correct. It is also the reason this is a Core
    ``insert`` rather than a raw ``text()`` one — the settlement-writer census
    in ``test_settled_outcomes_carry_no_price_5246`` recognises a SQL assignment
    and a ``.values()`` entry, and a hand-rolled ``INSERT … VALUES`` would have
    been a settlement writer that its own census could not see. A writer
    invisible to the guard is the failure that guard exists to prevent, so the
    statement is written in a form the population can be read from.
    ``opening_probability`` and ``calibration_probability`` are left
    NULL — we hold no forecast for a leg we never ingested, and inventing one
    would put a fabricated point on the published curve (gotcha #144).
    """
    from sqlalchemy import insert

    from app.utils.polymarket_champion_mint import MINTED, mint_verdict

    shape = (
        await session.execute(
            text("""
                SELECT COUNT(*) AS legs,
                       COUNT(*) FILTER (WHERE fo.is_winner) AS winners,
                       COUNT(*) FILTER (WHERE fo.external_id = :cid) AS held
                  FROM futures_outcomes fo
                 WHERE fo.market_id = :mid
            """),
            {"mid": market_id, "cid": condition_id},
        )
    ).one()

    verdict, name = mint_verdict(
        venue_closed=venue_closed,
        price=price,
        group_item_title=group_item_title,
        question=question,
        stored_legs=shape.legs or 0,
        stored_winners=shape.winners or 0,
        leg_already_held=bool(shape.held),
    )
    if verdict != MINTED:
        return verdict

    await session.execute(
        insert(FuturesOutcome).values(
            market_id=market_id,
            external_id=condition_id,
            name=name,
            is_winner=True,
            resolution_source="api_settlement",
            last_updated=func.now(),
            # `price_changed_at` is NOW() rather than the shared
            # `price_changed_at_value` predicate, and an INSERT is the one place
            # that is right: that helper answers "would this write change what
            # is stored", and for a row that does not exist yet the answer is
            # unconditionally yes. There is no prior value to compare against.
            price_changed_at=func.now(),
            **settled_price_values(True),
        )
    )
    logger.info(
        "Polymarket champion minted: market %s leg %s -> %r",
        market_id, condition_id, name,
    )
    return MINTED


#: Where the Gamma winner rail's last-run receipt is banked (#6564), and for
#: how long. The TTL matches the cursor's own week so the two expire together:
#: a receipt that outlives the cursor it describes would explain a value that
#: is no longer there.
_POLY_API_RUN_RECEIPT_KEY = "bainluck:pm_winner_backfill_last_run"
_POLY_API_RUN_RECEIPT_TTL = 86400 * 7


def _poly_api_run_receipt(stats: dict, last_max_id) -> dict:
    """The durable half of the rail's closing line, as a plain dict.

    Split from the Redis write so the published shape can be asserted without
    standing up Redis — and so the one question this exists to answer (did the
    cursor MOVE, and if not, what held it) is a property of a value a test can
    read, not of a log line a human has to be watching for.

    Deliberately omits ``terminal``/``terminal_reason``: both call sites bank
    BEFORE ``_finish`` stamps them, so publishing them here would publish a
    field that is unconditionally ``None``.
    """
    return {
        # The pair is the whole point. One number cannot distinguish a cursor
        # that advanced a page from one that advanced by four rows, and the
        # second is what a 275k backlog looks like from the inside.
        "cursor_before": last_max_id,
        "cursor_after": stats.get("cursor_value"),
        "cursor_advanced_by": (
            stats["cursor_value"] - last_max_id
            if isinstance(stats.get("cursor_value"), int)
            and isinstance(last_max_id, int)
            else None
        ),
        "cursor_op": stats.get("cursor_op"),
        "cursor_held": bool(stats.get("cursor_held")),
        "selected": stats.get("selected", 0),
        "completed": stats.get("completed", 0),
        "deferred": stats.get("deferred", 0),
        "markets_checked": stats.get("markets_checked", 0),
        "winners_set": stats.get("winners_set", 0),
        "voids_marked": stats.get("voids_marked", 0),
        "grades_retracted": stats.get("grades_retracted", 0),
        "no_result_reasons": dict(stats.get("no_result_reasons") or {}),
        "errors": len(stats.get("errors") or []),
        # 0 on a scheduled sweep. Present so a reader never mistakes a targeted
        # repair's deliberately-frozen cursor for a stalled sweep.
        "targeted": stats.get("targeted", 0),
        "ran_at": datetime.now(timezone.utc).isoformat(),
    }


def _bank_poly_api_run(stats: dict, last_max_id) -> None:
    """Persist the closing line where an admin surface can read it (#6564).

    The rail's decisive number — where the cursor sits and how far it moved —
    was emitted only to the dyno log, which ages out in hours. The alert that
    fires on the resulting coverage slide says "backfill may be stalled", so
    every reader checked liveness, found both tasks alive, and stopped; the
    cursor arithmetic underneath was never observable enough to falsify. This
    receipt is what makes it so.

    Best-effort on purpose, and warned rather than raised: a run that graded
    its markets has done its job, and must not be recorded as failed because
    its receipt did not write.
    """
    import json as _json

    try:
        from app.tasks.redis_state import get_redis_client

        get_redis_client().setex(
            _POLY_API_RUN_RECEIPT_KEY,
            _POLY_API_RUN_RECEIPT_TTL,
            _json.dumps(_poly_api_run_receipt(stats, last_max_id)),
        )
    except Exception as e:
        logger.warning(
            "Polymarket API winner backfill: receipt not banked: %s", e
        )


def _log_poly_api_run(stats: dict, last_max_id) -> None:
    """The Gamma winner rail's two closing lines, and its durable receipt,
    written from one place.

    #6110 gave the rail a second exit (a targeted run returns before the cursor
    decision), and a second exit with its own copy of the logging is how the two
    drift. Both paths call this, so a targeted repair and a scheduled sweep are
    read the same way in the dyno log.

    The receipt (#6564) rides the same single call site for the same reason —
    an exit that logged but did not bank would be a run that is invisible to
    the admin surface precisely when someone is looking for it.
    """
    _bank_poly_api_run(stats, last_max_id)
    logger.info(
        "Polymarket API winner backfill: cursor %s -> %s (selected %d, "
        "completed %d, deferred %d)",
        last_max_id,
        stats.get("cursor_value"),
        stats.get("selected", 0),
        stats.get("completed", 0),
        stats.get("deferred", 0),
    )
    logger.info(
        "Polymarket API winner backfill: %d checked, %d winners, %d losers, "
        "%d prices_synced, %d api_miss, %d no_match, %d not_settled, %d errors, "
        "%d champions minted %s",
        stats["markets_checked"],
        stats["winners_set"],
        stats["losers_set"],
        stats["prices_synced"],
        stats["api_miss"],
        stats["no_match"],
        stats["not_settled"],
        len(stats["errors"]),
        stats["champions_minted"],
        # The verdict tally rides the same line as the count so a log reader
        # never has to ask why a run minted nothing (#6110).
        stats["champion_mint"],
    )
    logger.info(
        "Polymarket API winner backfill: %d voided legs marked no result, "
        "%d unbacked losses taken back, legs with no winner by reason %s",
        stats.get("voids_marked", 0),
        stats.get("grades_retracted", 0),
        stats.get("no_result_reasons", {}),
    )


#: How many markets a TARGETED invocation may name (#6110). This is a repair
#: tool for rows a sentinel filed by id, not a second sweep — the scheduled,
#: cursor-paced form is the sweep, and a targeted run deliberately leaves its
#: cursor alone.
_TARGETED_MARKET_CAP = 500


# --- #10765: the recency head ------------------------------------------------
#
# The cursor below walks ~353k eligible rows ASCENDING by id, which is fair and
# does not finish: a market settled today sits at the id frontier and is reached
# only after a full wraparound. Gotcha #41's second clause — an oldest-first walk
# over a population whose interesting rows are the newest needs BOTH bounds —
# and the same shape #6734 fixed in `_sync_polymarket_resolved_status`.
#
# Why this rail and not that one. The ingest (`_process_event_batch`) stamps a
# closed event `status='resolved'` with 0/1 prices and NO grade; the status sweep
# selects `status != 'resolved'`, so a market the ingest closed first never
# enters it; `clob_resolve` selects `external_id LIKE '0x%'`, so event-keyed
# markets never enter that either. This phase is the one that grades
# resolved-but-ungraded rows, and it already grades every shape correctly once
# it reaches them (#7505's `_side1`, the event branch). It just never reaches
# the fresh ones. Specimen (#10762): Polymarket 63849227 / 63849229, the
# Brewers–Padres series, resolved 13:12:50Z on 10/08 with the Brewers legs at
# 1.000 and `is_winner` NULL — printed "Lost" one card below Kalshi's "Won".
# Measured the same day: 34,490 Polymarket markets settled in 72h, 25,467
# crowned; ~7.4k of the rest held an ungraded leg already priced >= 0.99.
#
# What the head may select, and why it cannot grade anything new:
#
# * a strict SUBSET of the cursor's own population — resolved, Polymarket, a
#   leg with `resolution_source IS NULL` (which the cursor's first HAVING arm
#   admits), and nothing crowned. So it changes only WHEN a row is reached.
# * settled inside the window, newest first. The window is the floor; rows that
#   age out of it are still the cursor's, exactly as before.
# * an ungraded leg whose STORED price is terminal. That is a selection rule
#   only — it spends the head on markets the venue has visibly finished. The
#   grade itself is read off Gamma's `outcomePrices` by the unchanged code
#   below; our own price never decides a verdict.
# * keyed by Gamma event id, so every head row goes down Phase B, where the
#   head's time share is enforced.
#
# The head never enters the cursor decision (`_selected_ids` is the cursor page
# alone) and gets at most half the run's wall clock, so the backlog is not
# starved by the arm built to stop starvation.
#
# The EXISTS form is deliberate: a JOIN + GROUP BY over this window planned a
# sequential scan of all 3.7M outcome rows (cost 374k); EXISTS plans a nested
# loop on `ix_futures_markets_settled_at` + `ix_futures_outcomes_market_id`
# (cost 57k). EXPLAINed against production 2026-10-08.
#
# The LIMIT is a ceiling on the select, not the head's throughput bound: the
# time share is. At 500 the first live run (v5609, 05:47Z 10/09) took 500 rows
# in 130 events and skipped none — the cap bound, not the clock — so the head
# cleared ~500 rows per run against ~1.5–2.5k arrivals a day, on the one caller
# that reaches it four times a day (backfill_winners stops at its budget guard
# before this phase). That tracks arrivals instead of draining them, and the
# specimen sat at rank ~697 behind them. 2000 rows ran in 3.1s under EXPLAIN
# ANALYZE on production the same morning; Gamma answers an event in ~0.3s, so
# the 150s share now binds first and skips the OLDEST head events (the select
# is newest-first). `head_reached_s` reports how far into the share it got.
_GAMMA_HEAD_WINDOW_HOURS = 72
_GAMMA_HEAD_LIMIT = 2000
_GAMMA_HEAD_TERMINAL_PRICE = 0.99
_GAMMA_HEAD_BUDGET_S = 150.0

_GAMMA_HEAD_SQL = """
    SELECT fm.id, fm.external_id, fm.group_type,
           fm.market_metadata->>'polymarket_event_id' AS poly_event_id
    FROM futures_markets fm
    WHERE fm.source = 'polymarket'
      AND fm.status = 'resolved'
      AND fm.settled_at > NOW() - make_interval(hours => :head_hours)
      AND fm.market_metadata->>'polymarket_event_id' IS NOT NULL
      AND EXISTS (
          SELECT 1 FROM futures_outcomes fo
          WHERE fo.market_id = fm.id
            AND fo.resolution_source IS NULL
            AND fo.current_probability >= :head_terminal
      )
      AND NOT EXISTS (
          SELECT 1 FROM futures_outcomes fw
          WHERE fw.market_id = fm.id AND fw.is_winner
      )
    ORDER BY fm.settled_at DESC, fm.id DESC
    LIMIT :head_limit
"""


def _gamma_head_stop_at(t0: float, stop_at: float) -> float:
    """When the head must yield. Pure.

    The earlier of its own budget and HALF of what the run has left, so a caller
    that hands this phase a short wall (backfill_winners at the end of its
    pipeline) still leaves the cursor its half.
    """
    return t0 + min(_GAMMA_HEAD_BUDGET_S, max(0.0, stop_at - t0) / 2.0)


def _merge_head_into_page(head_rows, cursor_rows):
    """``(rows_to_process, head_only_ids)``. Pure.

    Every head row first, in the head's newest-settled order, so Phase B
    reaches them before the deadline. A row in both lists is kept once, still
    in the head's position, and counted as a CURSOR row (it stays out of
    ``head_only_ids``), because the cursor's completeness accounting is the one
    that must see it.

    The position is the fix for the second half of #10765. It used to keep the
    shared row in the cursor's id order, behind every older row on the page. A
    market listed long ago that settled today (a weekly chart, a season future)
    has an old id, so once the cursor's page reached it, the head stopped
    giving it priority: the 05:47Z Oct 13 page began at 63719795 and held the
    Billboard markets 63874444/445/446 about 5,400 rows up, the deadline
    deferred them, and the head reported every row it still owned as complete.
    Moving a shared row forward cannot cost the cursor a row: it holds below
    its lowest unfinished id whatever order the page ran in, and the row is
    cursor work it would have spent the same call on later in the run.
    """
    cursor_ids = {r.id for r in cursor_rows}
    head_ids = {r.id for r in head_rows}
    head_only = [r for r in head_rows if r.id not in cursor_ids]
    rest = [r for r in cursor_rows if r.id not in head_ids]
    return list(head_rows) + rest, {r.id for r in head_only}


#: #6564 — how many voided legs one run may mark, and #11953 — how many stored
#: losses one run may take back. Separate budgets for separate work (gotcha
#: #34). What a full budget leaves is still selected by the next pass.
_VOID_MARK_CAP = 2000
_LOSS_RETRACT_CAP = 200

#: #6564 — days a new no-result mark is still asked about. A result the venue
#: states after it called the match off then replaces the mark (the grade writes
#: below do not look at the old source). After that the void is final, and the
#: rail stops reading it. Counted from the mark (`last_updated`, written with it;
#: a second "called off" writes nothing), not from the market's own date: a
#: market settled on its date alone can be called off weeks later.
_VOID_RECHECK_DAYS = 3

#: #11953 — a loss under the venue's name that the venue's numbers never backed:
#: a paid-out loser holds 0, and this leg still holds a price in the middle.
#: Only ever applied to a market with exactly ONE leg.
_UNBACKED_LOSS_SQL = """fo.is_winner IS FALSE
                      AND fo.resolution_source = 'api_settlement'
                      AND fo.current_probability > 0.05
                      AND fo.current_probability < 0.95"""

#: A voided leg nobody has graded gets the codebase's existing no-result mark
#: (`ungradeable_result`): it is outside the accuracy page, every reader already
#: treats it as "no result", and after `_VOID_RECHECK_DAYS` this rail stops asking
#: about it. A leg holding any grade is not touched.
_VOID_MARK_SQL = """
    UPDATE futures_outcomes fo
    SET is_winner = NULL,
        resolution_source = :mark,
        last_updated = NOW()
    WHERE fo.market_id = :mid
      AND fo.external_id = ANY(:cids)
      AND fo.resolution_source IS NULL
      AND fo.is_winner IS NOT TRUE
"""

#: The one-leg loss, taken back. ``:mark`` is the no-result mark for a void and
#: NULL for a leg the venue still has open: that one has no grade YET, so it
#: must stay in this rail's selection until the venue settles it.
_LOSS_RETRACT_SQL = f"""
    UPDATE futures_outcomes fo
    SET is_winner = NULL,
        resolution_source = :mark,
        last_updated = NOW()
    WHERE fo.market_id = :mid
      AND fo.external_id = ANY(:cids)
      AND {_UNBACKED_LOSS_SQL}
      AND NOT EXISTS (
          SELECT 1 FROM futures_outcomes sib
          WHERE sib.market_id = fo.market_id AND sib.id <> fo.id
      )
"""


async def _record_no_winner(session, row, market, condition_id, stats) -> None:
    """The venue named no winner for this leg: say why, and store what follows.

    One rule for #6564 and #11953 (`venue_no_result_reason`). Only two answers
    write anything: a void marks an ungraded leg and takes back a lone loss, and
    a leg still open takes back a lone loss. A dispute, an unstated result, a
    leftover price and an unreadable answer are counted and change nothing.
    """
    reason = venue_no_result_reason(market)
    lone_loss = bool(getattr(row, "lone_loss", False))
    if reason is None or (reason == NO_RESULT_OPEN and not lone_loss):
        return
    reasons = stats["no_result_reasons"]
    reasons[reason] = reasons.get(reason, 0) + 1
    if reason not in (NO_RESULT_VOID, NO_RESULT_OPEN):
        return
    void = reason == NO_RESULT_VOID
    leg_ids = [f"{condition_id}{suffix}" for suffix in ("", "_side1", "_yes", "_no")]
    if void and stats["voids_marked"] < _VOID_MARK_CAP:
        marked = await session.execute(
            text(_VOID_MARK_SQL),
            {"mid": row.id, "cids": leg_ids, "mark": RETRACTION_SOURCE},
        )
        stats["voids_marked"] += marked.rowcount
    if lone_loss and stats["grades_retracted"] < _LOSS_RETRACT_CAP:
        taken = await session.execute(
            text(_LOSS_RETRACT_SQL),
            {
                "mid": row.id,
                "cids": leg_ids,
                "mark": RETRACTION_SOURCE if void else None,
            },
        )
        stats["grades_retracted"] += taken.rowcount


def gamma_leg_settle_stmt(won: bool):
    """The negRisk-parent arm's settling UPDATE for one leg (#698).

    The arm used to write a leg's result in TWO statements: the leg's
    ``outcomePrices[0]`` into ``current_probability``, then ``is_winner`` and
    ``api_settlement`` in a second ORM update. The price it wrote was whatever
    the venue was quoting, so a leg could be stamped Lost over ``0.006`` or Won
    over ``0.95`` — a grade and a price that disagree, and a reader contract
    (``settlement_display``) that correctly prints such a row as Unknown.

    One statement now carries all of it: the grade, ``api_settlement``, and the
    terminal price through the shared :func:`settled_price_set_sql` (#5246), which
    also nulls the american odds and moves ``price_changed_at`` only on a real
    change (#2024). The caller reaches this only for a leg
    :func:`venue_terminal_leg_result` verified, so the 1 or the 0 written is the
    venue's payout, not a rounding of its quote.

    The WHERE is the arm's existing one — this market, this condition id — with
    no pending-settlement skip, so the rowcount still answers "do we hold this
    leg", which is what the champion mint below keys on. It also carries the
    shared duplicate-leg rule (Q487), as every winner write keyed on
    ``external_id`` does; the arm binds a bare Gamma condition id or its
    ``_side1`` companion, neither of which ends ``_yes``/``_no``, so the rule
    cannot fire on what this arm writes today.
    """
    price = SETTLED_YES_PRICE if won else SETTLED_NO_PRICE
    return text("""
        UPDATE futures_outcomes fo
           SET is_winner = """ + ("true" if won else "false") + """,
               resolution_source = 'api_settlement',
               last_updated = NOW(),
               """ + settled_price_set_sql(price) + """
         WHERE fo.market_id = :mid
           AND fo.external_id = :cid
           AND """ + DUPLICATE_CONDITION_LEG_SQL)


async def _backfill_polymarket_winners_from_api(
    limit: int = 500,
    deadline: float | None = None,
    market_ids: list[int] | None = None,
    recency_head: bool = False,
):
    """Phase 3: Fetch settlement prices from Polymarket Gamma API.

    For stuck Polymarket markets where current_probability didn't reach
    settlement extremes (0/1) OR where all outcomes are near-zero (the
    winning outcome's settlement price was never synced), fetches the
    event from the Gamma API and uses outcomePrices for resolution.

    Handles three market shapes:
    - NegRisk parent markets (external_id = event_id): iterate all API
      sub-markets, match each by condition_id against DB outcomes
    - Decomposed sub-markets (external_id = condition_id): direct lookup
    - Sub-market game props (outcome external_id = condition_id + _yes/_no)

    Uses GET /events/{event_id} (which returns settlement prices) and
    matches conditions by condition_id. The /markets/{id} endpoint does
    NOT accept condition_ids as path params.
    """
    import asyncio
    import json as _json
    from app.services.polymarket_api import PolymarketAPIService
    from app.utils.polymarket_champion_mint import MINTED as _CHAMPION_MINTED
    from app.utils.polymarket_champion_mint import venue_has_closed_the_leg
    from app.utils.polymarket_settlement_scan import venue_terminal_leg_result

    stats = {
        "markets_checked": 0,
        "winners_set": 0,
        "losers_set": 0,
        "prices_synced": 0,
        "api_miss": 0,
        "not_settled": 0,
        "no_match": 0,
        "unsupported_lookup": 0,
        # #6110. Champions this run STORED for a field that held none, and the
        # verdict tally behind that number. Both, because "minted 0" alone
        # cannot tell a run that found no holes from one that found them and
        # refused every candidate — and the refusals are where a wrong rule
        # would show first (gotcha #53).
        "champions_minted": 0,
        "champion_mint": {},
        # #11007. Legs this run left ungraded because the venue has not closed
        # them. Our `status = 'resolved'` selected the market; that is local
        # bookkeeping, not the venue's result, so an open leg's quote is never
        # read as its outcome.
        "legs_open_at_venue": 0,
        # #698. negRisk-parent legs the venue closed WITHOUT a verified payout
        # (UMA not resolved, or a quote rather than exact 1/0). Left exactly as
        # stored: no grade, no price, no mint.
        "legs_closed_without_verified_result": 0,
        # #6564. The same legs, by the venue's own reason: void, disputed,
        # not_stated, price_only, unreadable (and open, for #11953's class).
        "no_result_reasons": {},
        "voids_marked": 0,
        # #11953. One-leg losses taken back because the venue voided the market
        # or has not settled it.
        "grades_retracted": 0,
        "errors": [],
    }

    # CAL-P065 (#1912). Work this rail declines and names an owner for. A bare
    # counter could not say WHO was supposed to pick it up, so nobody could
    # check whether they had; these carry the owner, and `_finish` below turns
    # them into the terminal that stops a give-it-away run reading GREEN.
    _handoffs: list = []

    def _finish(s: dict) -> dict:
        from app.utils.pm_market_ownership import gamma_terminal, handoff_payload

        payload = handoff_payload(_handoffs)
        s["handoff"] = payload
        terminal, reason = gamma_terminal(
            markets_checked=s.get("markets_checked", 0),
            handed_off=payload["total"],
            orphaned=payload["orphaned"],
            errors=s.get("errors") or (),
        )
        s["terminal"] = terminal
        s["terminal_reason"] = reason
        return s

    # Resume from where last run left off
    from app.tasks.redis_state import get_redis_client

    _rc = get_redis_client()
    _offset_key = "bainluck:pm_winner_backfill_offset"
    _last_max_id = int(_rc.get(_offset_key) or 0)

    # #6110 — the TARGETED form, and the reason it exists. The scheduled form
    # is cursor-paced over 353,473 eligible rows ascending by id (measured
    # 2026-09-15), so a market in the middle of that order is reached when the
    # sweep gets there and not before. That is the right behaviour for a drain
    # and the wrong one for a named defect: the Settled Sentinel files ONE
    # market id, and the repair for it should not be "wait for the cursor".
    #
    # When `market_ids` is given this selects exactly those rows, in id order,
    # and — the load-bearing half — it neither READS nor WRITES the cursor. A
    # targeted run that advanced the shared cursor would skip every row between
    # it and the target, which is the CAL-P086A defect (selection is not
    # completion) arriving through a new door.
    _targeted = [int(m) for m in (market_ids or [])][:_TARGETED_MARKET_CAP]
    if _targeted:
        _last_max_id = 0

    async with get_task_session() as session:
        stuck = await session.execute(
            text(rf"""
                SELECT fm.id, fm.external_id, fm.group_type,
                       fm.market_metadata->>'polymarket_event_id' AS poly_event_id,
                       (COUNT(fo.id) = 1 AND BOOL_OR({_UNBACKED_LOSS_SQL}))
                           AS lone_loss
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.source = 'polymarket'
                  AND fm.status = 'resolved'
                  AND fm.id > :last_id
                  {"AND fm.id = ANY(:target_ids)" if _targeted else ""}
                GROUP BY fm.id, fm.mutually_exclusive, fm.resolution_date, fm.name
                HAVING BOOL_OR(
                    -- #6564: a voided leg carries the no-result mark. The venue has
                    -- answered for it, so the mark alone is no reason to ask again
                    -- (a new one is, for a few days, by the arm further down).
                    COALESCE(fo.resolution_source, '') NOT IN ('api_settlement', 'clean_resolution')
                    AND COALESCE(fo.resolution_source, '') <> '{RETRACTION_SOURCE}'
                )
                -- Queue #167 Item 2 (#999): also re-settle mutually-exclusive
                -- markets that clean_resolution crowned with >1 winner — a
                -- single-champion partition can't have two, so a stale neg_risk
                -- "Other" quote (gotcha #19) was wrongly co-crowned (the Women's
                -- Wimbledon two-winner bug). Authoritatively re-resolve from Gamma
                -- so the envelope crowns exactly one. Recency-bounded to ~90d
                -- because Gamma market data ages out (gotcha #35) — older ones
                -- can't be re-fetched and are left for the curve-exclusion net.
                -- Widened: a by-when DATE ladder crowned with >1 winner is the same
                -- bug but is often NOT flagged mutually_exclusive, so it slipped the
                -- net. OR-in a by-when name match so those get authoritatively
                -- re-settled too (the local collapse phase is the read-side backstop).
                OR ((fm.mutually_exclusive OR fm.name ~* '\yby\y' OR fm.name ~* '\ywhen\y')
                    AND SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) > 1
                    AND fm.resolution_date > NOW() - INTERVAL '90 days')
                -- #9394: a WINNER crowned only by `clean_resolution` has not been
                -- checked against the venue. That pass crowns any stored leg at
                -- >= 0.95, and `clean_resolution` is OVERWRITABLE for exactly
                -- that reason — but the first arm above excludes it, so once
                -- Pass 1 stamped a field this rail never looked at it again and
                -- the price crown was final in practice. Specimen 59433935 (TOUR
                -- Championship): 1 of the venue's 51 legs stored, Chris Gotterup,
                -- priced 0.99 off a 0.01/0.99 book on Aug 22 and never re-read;
                -- Pass 1 crowned him and Gamma, which says Gotterup Yes=0, was
                -- never asked. Bring such a market back here so the venue's
                -- result replaces the price. It leaves once graded: the matched
                -- winner row becomes `api_settlement`. Same 90d bound as above.
                OR (BOOL_OR(fo.is_winner AND fo.resolution_source = 'clean_resolution')
                    AND fm.resolution_date > NOW() - INTERVAL '90 days')
                -- #6564: a void stored lately is asked about again, so a result the
                -- venue corrects in those days still lands. An older one is final.
                OR BOOL_OR(fo.resolution_source = '{RETRACTION_SOURCE}'
                           AND fo.last_updated
                               > NOW() - INTERVAL '{_VOID_RECHECK_DAYS} days')
                -- #11953: a one-leg market stored as a loss under the venue's name
                -- while its price still sits in the middle. The first arm can never
                -- see it (its only leg is `api_settlement`), so a void or an
                -- unsettled match stayed a loss for ever. Asked once more: a real
                -- payout keeps the grade and moves the price, which leaves this arm.
                OR (COUNT(fo.id) = 1 AND BOOL_OR({_UNBACKED_LOSS_SQL}))
                ORDER BY fm.id ASC
                LIMIT :limit
            """),
            {
                "limit": limit,
                "last_id": _last_max_id,
                **({"target_ids": _targeted} if _targeted else {}),
            },
        )
        markets = stuck.all()

    # #10765: the recency head. Scheduled callers only — a targeted run names
    # its own rows, and the cursor-only callers keep exactly the old selection.
    head_rows: list = []
    stats["head_selected"] = 0
    stats["head_events"] = 0
    stats["head_events_skipped"] = 0
    stats["head_reached_s"] = None
    stats["head_in_cursor_page"] = 0
    stats["head_in_cursor_page_completed"] = 0
    if recency_head and not _targeted:
        try:
            async with get_task_session() as session:
                head_rows = (
                    await session.execute(
                        text(_GAMMA_HEAD_SQL),
                        {
                            "head_hours": _GAMMA_HEAD_WINDOW_HOURS,
                            "head_terminal": _GAMMA_HEAD_TERMINAL_PRICE,
                            "head_limit": _GAMMA_HEAD_LIMIT,
                        },
                    )
                ).all()
        except Exception as e:  # noqa: BLE001 — the backlog half must still run
            # A head we could not read is reported, never a reason to skip the
            # cursor's page (gotcha #42).
            stats["errors"].append(f"head: {str(e)[:160]}")
            head_rows = []

    if not markets:
        if _targeted:
            # A targeted run that matched nothing has NOT drained the sweep, and
            # deleting the shared cursor here would silently restart the whole
            # 353k-row drain from the oldest id.
            stats["targeted_no_match"] = True
            logger.info(
                "Polymarket API winner backfill: targeted run matched none of %s",
                _targeted,
            )
            return _finish(stats)
        # Wrapped around — reset cursor for next run
        _rc.delete(_offset_key)
        logger.info("Polymarket API winner backfill: nothing to do (reset cursor)")
        if not head_rows:
            # Still stamped: an un-terminalled early return classifies as the
            # legacy unknown, i.e. exactly as green as before. `markets_checked`
            # is 0 here, so this reports `checked_zero` — a wraparound and a
            # starved run are not the same fact and must not read the same.
            return _finish(stats)
        # #10765: the backlog wrapped but the head has fresh work. Process it;
        # the cursor decision below sees an empty page and is a no-op.

    # CAL-P086A (`C-WINNER-WRITER-1` [P0]): the cursor is NOT written here.
    #
    # It used to be — `max_id = max(row.id for row in markets)` followed by a
    # `setex`, with the comment "Save cursor for next run", three lines above
    # the first API call. Selecting a row is not checking it, so every early
    # stop below (throttle circuit-breaker, `_out_of_time`, transport error,
    # SIGKILL) skipped the whole page permanently, and the row came back only
    # after a full wraparound that a growing id frontier can prevent forever.
    #
    # The cursor is now decided at the END, from what actually completed. See
    # `_next_gamma_cursor_decision`. `_completed_ids` is the ledger: a row goes
    # in when this rail is FINISHED with it — graded, definitively 404, price
    # envelope not settled, or handed to another rail's registered owner — and
    # stays out when the answer was transient or never asked for.
    _selected_ids = [row.id for row in markets]
    _completed_ids: set = set()

    # #10765: head rows join the page AFTER `_selected_ids` is taken, so the
    # cursor decision is a statement about the cursor's page alone.
    markets, _head_only_ids = _merge_head_into_page(head_rows, markets)
    stats["head_selected"] = len(_head_only_ids)
    # Head rows the cursor's page also holds. They run in the head's position
    # but are counted in `completed`, never in `head_completed`, so without
    # this pair a run that never reached them still reads as a whole head.
    _head_in_page_ids = {r.id for r in head_rows} - _head_only_ids
    stats["head_in_cursor_page"] = len(_head_in_page_ids)

    # Separate markets by lookup strategy:
    # - With poly_event_id: group by event for batch event lookup
    # - Without: look up each market individually by condition_id
    by_event: dict[str, list] = {}
    by_condition: list = []
    for row in markets:
        if row.poly_event_id:
            by_event.setdefault(row.poly_event_id, []).append(row)
        else:
            by_condition.append(row)
    # #10765: events made only of head rows are the ones the head's time share
    # governs. An event that also carries a cursor row is the cursor's work and
    # is never skipped on the head's clock.
    _head_only_events = {
        eid for eid, rows in by_event.items()
        if all(r.id in _head_only_ids for r in rows)
    }
    stats["head_events"] = len(_head_only_events)

    logger.info(
        "Polymarket API winner backfill: %d by event (%d events), %d by condition",
        sum(len(v) for v in by_event.values()),
        len(by_event),
        len(by_condition),
    )

    import time as _time

    _t0 = _time.monotonic()
    # The STANDALONE budget, for a caller that passes no deadline. Note the
    # comment it has always carried: it is sized against `resolve_winners`'
    # 540s soft limit. That is a fact about ONE of its two callers.
    _MAX_RUNTIME = 420  # 7 min (resolve_winners has 9 min soft limit)

    # #1884-adjacent, queue 357 — the actual cause of backfill_winners' five
    # consecutive SoftTimeLimitExceeded.
    #
    # `backfill_winners` (soft_time_limit=840) calls this at roughly t=426s,
    # after score_resolution + kalshi_api + kalshi_markets_api. A self-budget of
    # 420s measured from ITS OWN _t0 then permits 426 + 420 = 846s > 840. The
    # callee obeys its budget perfectly and the task still dies: a budget
    # measured from the wrong zero is not a budget, it is a duration.
    #
    # The caller's pre-phase guard at the call site cannot save it either — that
    # guard tests ENTRY (413.9s left > _BUDGET_MARGIN_S = 300, so it passes) and
    # then has no further say for the next seven minutes. This is why #991
    # raising the margin 240 -> 300 bought time rather than fixing it.
    #
    # So take the EARLIER of the two. The absolute deadline wins whenever the
    # caller knows the wall; the self-budget still governs a standalone run.
    _stop_at = _effective_stop_at(_t0, _MAX_RUNTIME, deadline)

    def _out_of_time() -> bool:
        return _time.monotonic() >= _stop_at

    def _snapshot_stats_counters(s: dict) -> dict:
        return {
            k: (dict(v) if isinstance(v, dict) else v)
            for k, v in s.items()
            if k != "errors" and not isinstance(v, list)
        }

    def _restore_stats_counters(s: dict, snap: dict) -> None:
        for k, v in snap.items():
            s[k] = dict(v) if isinstance(v, dict) else v

    # Dead-CID cache: skip condition_ids that returned a definitive 404 before.
    _dead_key = "bainluck:poly_dead_cids"
    # #985: one-time purge of the polluted dead set. The old _fetch_market cached
    # 429 rate-limits (and any error) as "dead" (gotcha #36), so real markets —
    # incl. flagship ones (2024 US Presidential, $286M US×Iran ceasefire) — were
    # wrongly marked dead and skipped forever. Purge once after this fix so they
    # get re-fetched; genuine 404s are re-added correctly by the 404-only
    # classification below.
    _purge_flag = "bainluck:poly_dead_purged_v2"
    if not _rc.get(_purge_flag):
        _purged = _rc.delete(_dead_key)
        _rc.setex(_purge_flag, 86400 * 30, "1")
        logger.info(
            "Polymarket dead-cid set PURGED once (#985 429-pollution fix; key existed=%s)",
            _purged,
        )
    dead_cids = _rc.smembers(_dead_key)
    dead_cids = {c.decode() if isinstance(c, bytes) else c for c in dead_cids}

    service = PolymarketAPIService()
    try:
        # --- Phase A: Condition-ID lookups (concurrent) ---
        # #985: low concurrency — re-fetching the (now un-skipped) backlog at
        # semaphore-10 saturated Gamma's rate limit (a verify run hit 6000/6000
        # 429). Throttle to a gentle, sustainable rate so fetches succeed.
        sem = asyncio.Semaphore(3)

        async def _fetch_market(cid):
            # #985: returns (cid, data_or_None, definitive). definitive=True means
            # the API gave an authoritative answer — a market dict, or a true 404
            # (None). definitive=False means transient (429/error/timeout): the
            # caller must NOT cache it dead (gotcha #36); retry it next run.
            async with sem:
                for _attempt in range(3):
                    try:
                        return cid, await service.get_market_by_condition(str(cid)), True
                    except Exception as e:
                        if "429" in str(e) or "rate" in str(e).lower():
                            await asyncio.sleep(min(5 * (_attempt + 1), 20))  # #985: harder backoff
                            continue
                        return cid, None, False  # non-429 transient — not definitive
                return cid, None, False  # 429-exhausted — not definitive, retry next run

        # CAL-P003: Gamma's `GET /markets/{id}` takes a NUMERIC Gamma market id.
        # Handed a 0x… condition_id it answers `422 {"error":"invalid integer"}` —
        # verified against production 2026-08-07. That is a 4xx, so
        # `get_market_by_condition` re-raises it (it returns None only for 404),
        # `_fetch_market` sees a non-429 exception and reports it as NON-definitive,
        # and the batch circuit-breaker below then reads a batch of structural 422s
        # as "Gamma is throttling us" and STOPS the whole run — every run, logging
        # the burn as `rate_limited`. A wrong endpoint was wearing a rate limit's
        # clothes (gotcha #36's shape: a non-404 must never be read as "not found",
        # and here it was being read as something even more misleading).
        #
        # 0x… ids are simply not addressable on this endpoint, so don't spend a
        # request discovering that. They are the CLOB rail's cohort (clob_resolve,
        # binding mapper spec) — counted here, owned there.
        #
        # CAL-P065 (#1912) — "owned there" WAS NOT TRUE, and this counter is
        # where it hid. `clob_resolve_drain`'s scheduled invocation selected
        # `_COHORT_DROPPED`, whose HAVING over all-NULL resolution_sources is
        # NULL and never TRUE, so the receiving rail could not select the
        # markets named here even in principle. 9,748 per run were handed to a
        # predicate that excludes them by construction, and this task reported
        # `health: healthy` throughout, because a bare `unsupported_lookup`
        # count cannot distinguish a delegation from a discard (gotcha #53).
        #
        # The skip itself is still correct — Gamma answers 422 to a
        # condition_id. What changed is that the handoff now NAMES its owner
        # via the shared registry and rides the terminal below, so a run that
        # gave away 97.5% of its pull can no longer read complete.
        from app.utils.pm_market_ownership import split_gamma_by_id_candidates

        # The split, the count and the named owner come back as one object, so
        # the partition cannot drift from the number reported for it. INT-080:
        # the previous form computed the same count as a subtraction and a test
        # asserted on that literal expression, so an equivalent rewrite failed a
        # gate while changing no behaviour. The routing is testable directly now.
        _routing = split_gamma_by_id_candidates(by_condition)
        _addressable = list(_routing.addressable)
        stats["unsupported_lookup"] = _routing.unsupported_lookup
        _handoffs.append(_routing.handoff)
        alive_conditions = [r for r in _addressable if r.external_id not in dead_cids]
        stats["skipped_dead"] = len(_addressable) - len(alive_conditions)

        # A handed-off row is COMPLETED for cursor purposes and it is important
        # that it is. These are ~97.5% of a typical pull; treating a structural
        # refusal as unfinished work would pin the cursor below the first `0x`
        # id forever and starve the addressable rows above it — the #41 lesson
        # arriving through the cursor instead of through the ORDER BY. Gamma has
        # finished with them: it routed them to a named owner. Whether that
        # owner drains them is `clob_terminal`'s question, not this cursor's.
        _completed_ids.update(r.id for r in _routing.handed)
        # Already-known-dead condition ids were definitively 404'd on an earlier
        # run; skipping them is a decision, not a deferral.
        _completed_ids.update(
            r.id for r in _addressable if r.external_id in dead_cids
        )
        _id_by_cid = {r.external_id: r.id for r in alive_conditions}

        for batch_start in range(0, len(alive_conditions), 200):
            if _out_of_time():
                stats["deadline_hit"] = "phase_a"
                break
            batch = alive_conditions[batch_start : batch_start + 200]
            results = await asyncio.gather(
                *[_fetch_market(r.external_id) for r in batch]
            )
            # #985 circuit-breaker: if Gamma is throttling us (most of the batch
            # 429'd), STOP the run — these are not dead, they retry next run.
            # Prevents the 6000/6000 rate_limited burn that makes zero progress
            # and only deepens the throttle. The drain resumes (cursor) next run.
            _batch_rl = sum(1 for _c, _md, _df in results if _md is None and not _df)
            if results and _batch_rl >= 0.8 * len(results):
                stats["rate_limited"] = stats.get("rate_limited", 0) + _batch_rl
                stats["throttled_stop"] = True
                logger.warning(
                    "Polymarket resolver: Gamma throttling (%d/%d 429 in batch) — "
                    "stopping run early; resumes next run", _batch_rl, len(results),
                )
                break

            if _out_of_time():
                stats["deadline_hit"] = "phase_a"
                break

            _phase_a_stats_snap = _snapshot_stats_counters(stats)
            _phase_a_completed_ids: set = set()
            _phase_a_deadline_hit = False
            try:
                async with open_task_session_with_idle_timeout(
                    get_task_session,
                    idle_in_transaction_session_timeout_ms=30_000,
                ) as session:
                    for cid, market_data, definitive in results:
                        if _out_of_time():
                            stats["deadline_hit"] = "phase_a"
                            _phase_a_deadline_hit = True
                            break
                        stats["markets_checked"] += 1
                        if market_data is None:
                            if definitive:
                                # genuine 404 — safe to cache dead
                                stats["api_miss"] += 1
                                _rc.sadd(_dead_key, cid)
                                _phase_a_completed_ids.add(_id_by_cid.get(cid))
                            else:
                                # transient (429/error) — DO NOT mark dead; retry next
                                # run. CAL-P086A: and DO NOT let the cursor past it,
                                # which is the same sentence one layer down. Caching
                                # it dead and skipping it with the cursor are the
                                # same mistake against two different stores.
                                stats["rate_limited"] = stats.get("rate_limited", 0) + 1
                            continue

                        prices_raw = (
                            market_data.get("outcomePrices")
                            or market_data.get("outcome_prices")
                            or []
                        )
                        if isinstance(prices_raw, str):
                            try:
                                prices_raw = _json.loads(prices_raw)
                            except (ValueError, TypeError):
                                prices_raw = []
                        try:
                            prices = [float(p) for p in prices_raw]
                        except (ValueError, TypeError):
                            prices = []

                        if not prices or len(prices) < 2:
                            stats["not_settled"] += 1
                            _phase_a_completed_ids.add(_id_by_cid.get(cid))
                            continue

                        if max(prices) < 0.90 or min(prices) > 0.10:
                            stats["not_settled"] += 1
                            _phase_a_completed_ids.add(_id_by_cid.get(cid))
                            continue

                        # #11007: a terminal-looking quote on an open market is a
                        # price, not a result — see the negRisk branch below.
                        if not venue_has_closed_the_leg(market_data.get("closed")):
                            stats["legs_open_at_venue"] += 1
                            _phase_a_completed_ids.add(_id_by_cid.get(cid))
                            continue

                        yes_won = prices[0] >= 0.90
                        stats["prices_synced"] += 1

                        r_w = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET current_probability = :price,
                                    is_winner = :won,
                                    resolution_source = 'api_settlement',
                                    last_updated = NOW()
                                WHERE fo.external_id = :cid
                                  AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                                  -- Q487: external_id is NOT unique; a duplicate
                                  -- condition leg must not be crowned here either.
                                  AND """ + DUPLICATE_CONDITION_LEG_SQL + """
                            """),
                            {"price": prices[0], "won": yes_won, "cid": cid},
                        )
                        if r_w.rowcount > 0:
                            stats[
                                "winners_set" if yes_won else "losers_set"
                            ] += r_w.rowcount

                        # Also resolve the _no counterpart
                        no_cid = f"{cid}_no"
                        r_n = await session.execute(
                            text("""
                                UPDATE futures_outcomes fo
                                SET current_probability = :price,
                                    is_winner = :won,
                                    resolution_source = 'api_settlement',
                                    last_updated = NOW()
                                WHERE fo.external_id = :cid
                                  AND COALESCE(fo.resolution_source, '') NOT IN """ + AUTHORITATIVE_SOURCES_SQL + """
                                  -- Q487: external_id is NOT unique; a duplicate
                                  -- condition leg must not be crowned here either.
                                  AND """ + DUPLICATE_CONDITION_LEG_SQL + """
                            """),
                            {
                                "price": (
                                    prices[1] if len(prices) > 1 else (1.0 - prices[0])
                                ),
                                "won": not yes_won,
                                "cid": no_cid,
                            },
                        )
                        if r_n.rowcount > 0:
                            stats[
                                "losers_set" if yes_won else "winners_set"
                            ] += r_n.rowcount
                        _phase_a_completed_ids.add(_id_by_cid.get(cid))

                    await session.commit()
                    _completed_ids.update(_phase_a_completed_ids)
            except Exception:
                _restore_stats_counters(stats, _phase_a_stats_snap)
                raise

            if _phase_a_deadline_hit:
                break

        # Set TTL on dead CIDs cache
        _rc.expire(_dead_key, 86400 * 7)

        # --- Phase B: Event-ID lookups (original logic) ---
        event_ids = list(by_event.keys())
        # #10765: the head's share is taken from what is left HERE, after
        # Phase A, so a slow condition-id phase cannot spend it before the head
        # has started.
        _head_t0 = _time.monotonic()
        _head_stop_at = _gamma_head_stop_at(_head_t0, _stop_at)
        _head_last_entered = None
        batch_size = 20
        _phase_b_deadline_hit = False
        for batch_start in range(0, len(event_ids), batch_size):
            if _out_of_time():
                stats["deadline_hit"] = "phase_b"
                logger.info(
                    "Polymarket API backfill: time limit, stopping after %d/%d events",
                    batch_start,
                    len(event_ids),
                )
                break
            batch = event_ids[batch_start : batch_start + batch_size]

            # #16877: fetch Gamma payloads with NO DB session open so serial
            # HTTP round-trips and 429 sleeps never hold a transaction/xmin
            # snapshot on futures_outcomes across the batch.
            _fetched_events: list[tuple[str, dict]] = []
            for event_id in batch:
                # The longest uninterrupted operation in the whole task:
                # 200 SERIAL Gamma round-trips with a retry/backoff on each.
                # A boundary-only check lets one batch run for minutes past
                # the wall — the budget-guard-inner-op gotcha, which is what
                # `_out_of_time()` at the batch edge alone would still have.
                # Checked per EVENT, so the overshoot is one HTTP call.
                if _out_of_time():
                    stats["deadline_hit"] = "phase_b_inner"
                    break
                if (
                    event_id in _head_only_events
                    and _time.monotonic() >= _head_stop_at
                ):
                    # The head's share is spent. Its rows are not the
                    # cursor's ledger, so skipping them moves nothing; the
                    # next run's head selects them again.
                    stats["head_events_skipped"] += 1
                    continue
                if event_id in _head_only_events:
                    _head_last_entered = _time.monotonic()
                # CAL-P086A: split "Gamma answered, and the answer is no
                # such event" from "Gamma did not answer". Both used to
                # arrive here as `event_data = None` and both were counted
                # as `api_miss` — an empty result and a failure wearing the
                # same number, which is gotcha #53 exactly. The cursor now
                # depends on the difference: a definitive miss is finished
                # work, a transient is not.
                _definitive = True
                try:
                    event_data = await service.get_event_by_id(str(event_id))
                except Exception as e:
                    if "429" in str(e) or "rate" in str(e).lower():
                        await asyncio.sleep(2)
                    event_data = None
                    _definitive = False
                if not event_data:
                    for row in by_event[event_id]:
                        stats["markets_checked"] += 1
                        if _definitive:
                            stats["api_miss"] += 1
                            _completed_ids.add(row.id)
                        else:
                            stats["rate_limited"] = (
                                stats.get("rate_limited", 0) + 1
                            )
                    continue
                _fetched_events.append((event_id, event_data))

            if _fetched_events:
                _batch_stats_snap = _snapshot_stats_counters(stats)
                _batch_completed_ids: set = set()
                try:
                    async with open_task_session_with_idle_timeout(
                        get_task_session,
                        idle_in_transaction_session_timeout_ms=30_000,
                    ) as session:
                        for _event_idx, (event_id, event_data) in enumerate(
                            _fetched_events
                        ):
                            # Allow event 0 whose fetch started before the
                            # deadline (matches master single-event write-through
                            # and #10765's _OneCallWall contract), then enforce
                            # the deadline before every subsequent write.
                            if _event_idx > 0 and _out_of_time():
                                stats["deadline_hit"] = "phase_b_inner"
                                _phase_b_deadline_hit = True
                                break

                            api_markets = event_data.get("markets") or []
                            # Index by condition_id for fast lookup
                            by_cond = {}
                            for m in api_markets:
                                cid = m.get("conditionId") or m.get("condition_id") or ""
                                if cid:
                                    by_cond[str(cid)] = m

                            for row in by_event[event_id]:
                                stats["markets_checked"] += 1
                                condition_id = row.external_id
                                is_negrisk = row.group_type == "negrisk"

                                # NegRisk parent markets: external_id = event_id.
                                # Must iterate ALL API sub-markets and match each
                                # condition_id against DB outcomes on this market.
                                if is_negrisk or (
                                    condition_id == event_id and len(api_markets) > 1
                                ):
                                    market_resolved = False
                                    for m in api_markets:
                                        m_cid = str(
                                            m.get("conditionId") or m.get("condition_id") or ""
                                        )
                                        if not m_cid:
                                            continue

                                        # #11007 — GRADE ONLY A LEG THE VENUE HAS
                                        # CLOSED. This branch used to grade every
                                        # sub-market of the event on its quote
                                        # (`>= 0.90` won, anything else lost), and the
                                        # only gate in front of it is OUR
                                        # `status = 'resolved'`, which an elapsed or
                                        # wrong `resolution_date` can write with no
                                        # venue result behind it. Specimen: parent
                                        # 113883, Gamma 106884 ("Fed rate cut by...?"),
                                        # resolved by us on 2026-07-21 on a stored
                                        # `resolution_date` of 2026-06-17 while the
                                        # venue's own event runs to 2028. On 2026-09-28
                                        # this loop stamped the October 2026 leg
                                        # (`closed: false`, quoted 0.0095) and the
                                        # December 2026 leg (`closed: false`, 0.023)
                                        # `is_winner=false, resolution_source=
                                        # 'api_settlement'`, and the page printed both
                                        # meetings as Lost a month before the first one
                                        # met. `api_settlement` is authoritative, so no
                                        # later pass could take it back.
                                        #
                                        # `closed` is the venue's own statement that the
                                        # leg is settled — the flag the champion mint
                                        # below already demands (CERT-2893), reused so
                                        # the two cannot disagree. An open leg is left
                                        # exactly as it was: no grade and no price sync
                                        # (its live price belongs to the poll). A field
                                        # that genuinely closed sends `closed: true` on
                                        # every leg, so it grades as before.
                                        if not venue_has_closed_the_leg(m.get("closed")):
                                            stats["legs_open_at_venue"] += 1
                                            await _record_no_winner(
                                                session, row, m, m_cid, stats
                                            )
                                            continue

                                        # #698 — GRADE ONLY A PAYOUT THE VENUE HAS
                                        # VERIFIED. `closed` (above) says the leg stopped
                                        # trading; it does not say what it paid. This arm
                                        # used to read `outcomePrices[0] >= 0.90` as Won
                                        # and anything else as Lost, so a closed leg
                                        # still carrying its last quote was stamped Lost
                                        # at 0.006 or Won at 0.95, and the quote itself
                                        # was written as the price in a SEPARATE
                                        # statement from the grade. `api_settlement` is
                                        # authoritative, so no later pass took it back.
                                        #
                                        # Now a leg is graded only when
                                        # `venue_terminal_leg_result` reads the existing
                                        # verified-result contract (closed, UMA resolved,
                                        # exact 1/0 payout — the same one
                                        # `polymarket_ws.gamma_resolution_verdict` reads).
                                        # Anything else is left exactly as stored — no
                                        # grade, no price, no mint — and counted.
                                        leg_won = venue_terminal_leg_result(m)
                                        if leg_won is None:
                                            stats["legs_closed_without_verified_result"] += 1
                                            await _record_no_winner(
                                                session, row, m, m_cid, stats
                                            )
                                            continue

                                        # Grade, source and terminal price in ONE
                                        # statement, so the three cannot diverge.
                                        r = await session.execute(
                                            gamma_leg_settle_stmt(leg_won),
                                            {"mid": row.id, "cid": m_cid},
                                        )
                                        if r.rowcount > 0:
                                            market_resolved = True
                                            if leg_won:
                                                stats["winners_set"] += r.rowcount
                                            else:
                                                stats["losers_set"] += r.rowcount

                                            # #7505 — the companion, on THIS branch too.
                                            #
                                            # 🔴 A SINGLE-MARKET EVENT CAN REACH EITHER
                                            # BRANCH, and only one of them was patched
                                            # at first. `group_type` is assigned
                                            # `negrisk` on `event.neg_risk` BEFORE the
                                            # market count is consulted
                                            # (`tasks/polymarket.py`), so a
                                            # sole-moneyline negRisk event is written
                                            # with `group_type='negrisk'` AND reaches
                                            # `_parent_outcome_data`'s single-market
                                            # branch — it can carry a companion and it
                                            # arrives HERE, not at the bare branch
                                            # below. Measured on production 2026-09-21
                                            # over Polymarket `% vs%` markets holding
                                            # one leg and keyed by event id:
                                            # polymarket_event 7,379 · polymarket_single
                                            # 6,198 · null 2,330 · **negrisk 1,931**.
                                            # Covering only the other branch would have
                                            # left 11% of the population ungraded while
                                            # every test passed.
                                            #
                                            # Unreachable on a real ladder by
                                            # construction: `_side1` is only ever
                                            # written beside a BARE condition id on a
                                            # sole-moneyline row, so on a many-legged
                                            # negRisk field this key matches nothing and
                                            # the statement is a no-op. The companion is
                                            # `outcomes[1]` of the same index-aligned
                                            # payout the leg was verified on, so its
                                            # result is the other side of that one
                                            # verdict, written by the same statement.
                                            r_c = await session.execute(
                                                gamma_leg_settle_stmt(not leg_won),
                                                {"mid": row.id, "cid": f"{m_cid}_side1"},
                                            )
                                            if r_c.rowcount > 0:
                                                if leg_won:
                                                    stats["losers_set"] += r_c.rowcount
                                                else:
                                                    stats["winners_set"] += r_c.rowcount
                                        elif leg_won:
                                            # #6110 — the update matched nothing and the
                                            # venue says this leg WON. That is the one
                                            # shape this rail could never repair: the
                                            # champion of a field we ingested without
                                            # him. Every other zero-row update is a
                                            # loser we do not hold, which is ordinary
                                            # (a 71-leg event against 30 stored legs)
                                            # and must stay ordinary — we never mint a
                                            # loss.
                                            _verdict = await _mint_missing_champion_leg(
                                                session,
                                                market_id=row.id,
                                                condition_id=m_cid,
                                                # The venue's own per-leg flag, raw from
                                                # the Gamma payload and normalised by
                                                # the decision module. A mint needs that
                                                # evidence (CERT-2893); #698 reaches
                                                # here only for a verified payout, so the
                                                # flag is already `True`, and the
                                                # decision module still checks it.
                                                venue_closed=m.get("closed"),
                                                # Verified above: the Yes payout is
                                                # exactly 1.
                                                price=1.0,
                                                group_item_title=m.get("groupItemTitle"),
                                                question=m.get("question"),
                                            )
                                            stats["champion_mint"][_verdict] = (
                                                stats["champion_mint"].get(_verdict, 0) + 1
                                            )
                                            if _verdict == _CHAMPION_MINTED:
                                                market_resolved = True
                                                stats["champions_minted"] += 1

                                    if not market_resolved:
                                        stats["no_match"] += 1
                                    continue

                                # For decomposed sub-markets: external_id = condition_id
                                market_data = by_cond.get(condition_id)

                                # For parent markets: external_id = event_id, try first condition
                                if (
                                    not market_data
                                    and condition_id == event_id
                                    and len(api_markets) == 1
                                ):
                                    market_data = api_markets[0]

                                if not market_data:
                                    stats["no_match"] += 1
                                    continue

                                prices_raw = (
                                    market_data.get("outcomePrices")
                                    or market_data.get("outcome_prices")
                                    or []
                                )
                                if isinstance(prices_raw, str):
                                    try:
                                        prices_raw = _json.loads(prices_raw)
                                    except (ValueError, TypeError):
                                        prices_raw = []

                                try:
                                    prices = [float(p) for p in prices_raw]
                                except (ValueError, TypeError):
                                    prices = []

                                cid = (
                                    market_data.get("conditionId")
                                    or market_data.get("condition_id")
                                    or condition_id
                                )

                                if len(prices) < 2:
                                    stats["not_settled"] += 1
                                    await _record_no_winner(
                                        session, row, market_data, cid, stats
                                    )
                                    continue

                                if max(prices) < 0.90 or min(prices) > 0.10:
                                    stats["not_settled"] += 1
                                    await _record_no_winner(
                                        session, row, market_data, cid, stats
                                    )
                                    continue

                                # #11007: same rule as the negRisk branch above.
                                if not venue_has_closed_the_leg(market_data.get("closed")):
                                    stats["legs_open_at_venue"] += 1
                                    await _record_no_winner(
                                        session, row, market_data, cid, stats
                                    )
                                    continue

                                # Determine winner from settlement prices
                                yes_won = prices[0] >= 0.90

                                # Sync settlement price to current_probability
                                await session.execute(
                                    text("""
                                        UPDATE futures_outcomes
                                        SET current_probability = :price
                                        WHERE market_id = :mid
                                          AND external_id = :cid
                                          AND (current_probability IS NULL
                                               OR ABS(current_probability - :price) > 0.001)
                                    """),
                                    {"price": prices[0], "mid": row.id, "cid": cid},
                                )

                                # Try bare condition_id first (NegRisk + single-market),
                                # then _yes/_no suffix (sub-market game props)
                                r_bare = await session.execute(
                                    update(FuturesOutcome)
                                    .where(
                                        FuturesOutcome.market_id == row.id,
                                        FuturesOutcome.external_id == cid,
                                    )
                                    .values(
                                        is_winner=yes_won,
                                        resolution_source="api_settlement",
                                        last_updated=func.now(),
                                    )
                                )

                                if r_bare.rowcount > 0:
                                    if yes_won:
                                        stats["winners_set"] += r_bare.rowcount
                                    else:
                                        stats["losers_set"] += r_bare.rowcount

                                    # #7505 — AND THE COMPANION, WHICH IS THE OTHER HALF
                                    # OF THIS MARKET'S ANSWER.
                                    #
                                    # A sole-moneyline event stores `cid` and
                                    # `{cid}_side1` — the venue's `outcomes[0]` and
                                    # `outcomes[1]` — because the decomposition that
                                    # would have made a `_yes`/`_no` pair is gated on the
                                    # event having more than one market and never runs.
                                    # The bare update above crowns one side and returns,
                                    # so the companion stayed ungraded for ever: a
                                    # settled fight showing a result for one fighter and
                                    # a live-looking price for the other, which is the
                                    # `settled means settled` rule broken on the same
                                    # card it was just satisfied on.
                                    #
                                    # 🔴 NOT AN INFERENCE — THE SAME INDEX ALIGNMENT THE
                                    # GRADE ITSELF RESTS ON. `yes_won` is
                                    # `prices[0] >= 0.90`, and Gamma serves
                                    # `outcomePrices` index-aligned with `outcomes`;
                                    # ingest wrote the bare leg from `outcomes[0]` and
                                    # `_side1` from `outcomes[1]` off that same array. So
                                    # `not yes_won` for the companion is the same
                                    # statement as `yes_won` for the bare row, read one
                                    # index along. The `len(prices) < 2` refusal and the
                                    # `max >= 0.90 / min <= 0.10` decidedness gate above
                                    # both already hold here, so `prices[1]` exists and
                                    # the pair is genuinely decided.
                                    #
                                    # Scoped to `market_id` AND the exact `_side1` key,
                                    # and written with the same statement shape as
                                    # `r_bare` rather than the guarded form used
                                    # elsewhere in this module: two sides of one pair
                                    # graded under two different rules is the defect
                                    # class, not the fix for it. A market with no
                                    # companion matches nothing and is byte-identical.
                                    await session.execute(
                                        text("""
                                            UPDATE futures_outcomes
                                            SET current_probability = :price
                                            WHERE market_id = :mid
                                              AND external_id = :cid
                                              AND (current_probability IS NULL
                                                   OR ABS(current_probability - :price) > 0.001)
                                        """),
                                        {
                                            "price": prices[1],
                                            "mid": row.id,
                                            "cid": f"{cid}_side1",
                                        },
                                    )
                                    r_side1 = await session.execute(
                                        update(FuturesOutcome)
                                        .where(
                                            FuturesOutcome.market_id == row.id,
                                            FuturesOutcome.external_id == f"{cid}_side1",
                                        )
                                        .values(
                                            is_winner=(not yes_won),
                                            resolution_source="api_settlement",
                                            last_updated=func.now(),
                                        )
                                    )
                                    if r_side1.rowcount > 0:
                                        if yes_won:
                                            stats["losers_set"] += r_side1.rowcount
                                        else:
                                            stats["winners_set"] += r_side1.rowcount
                                else:
                                    # Sub-market game props: outcomes have _yes/_no suffix
                                    r1 = await session.execute(
                                        update(FuturesOutcome)
                                        .where(
                                            FuturesOutcome.market_id == row.id,
                                            FuturesOutcome.external_id == f"{cid}_yes",
                                        )
                                        .values(
                                            is_winner=yes_won,
                                            resolution_source="api_settlement",
                                            last_updated=func.now(),
                                        )
                                    )
                                    r2 = await session.execute(
                                        update(FuturesOutcome)
                                        .where(
                                            FuturesOutcome.market_id == row.id,
                                            FuturesOutcome.external_id == f"{cid}_no",
                                        )
                                        .values(
                                            is_winner=(not yes_won),
                                            resolution_source="api_settlement",
                                            last_updated=func.now(),
                                        )
                                    )
                                    if r1.rowcount + r2.rowcount > 0:
                                        if yes_won:
                                            stats["winners_set"] += r1.rowcount
                                            stats["losers_set"] += r2.rowcount
                                        else:
                                            stats["losers_set"] += r1.rowcount
                                            stats["winners_set"] += r2.rowcount

                            _batch_completed_ids.update(
                                r.id for r in by_event[event_id]
                            )

                        if _batch_completed_ids:
                            await session.commit()
                            _completed_ids.update(_batch_completed_ids)
                except Exception:
                    _restore_stats_counters(stats, _batch_stats_snap)
                    raise

            if _phase_b_deadline_hit or _out_of_time():
                stats.setdefault("deadline_hit", "phase_b_inner")
                break

            _processed_end = min(batch_start + batch_size, len(event_ids))
            if _processed_end % 200 == 0 or _processed_end == len(event_ids):
                logger.info(
                    "Polymarket API backfill: %d/%d events, %d winners, %d losers, "
                    "%d prices_synced, %d miss",
                    _processed_end,
                    len(event_ids),
                    stats["winners_set"],
                    stats["losers_set"],
                    stats["prices_synced"],
                    stats["api_miss"],
                )
                if _processed_end < len(event_ids):
                    await asyncio.sleep(0.3)

        # #10765: seconds into the head's share when its last head event began.
        # Near `_GAMMA_HEAD_BUDGET_S` with skips ⇒ the clock bound it; well
        # under with no skips ⇒ the select ran out first.
        if _head_last_entered is not None:
            stats["head_reached_s"] = round(_head_last_entered - _head_t0, 1)

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Polymarket API winner backfill error: %s", e)
    finally:
        await service.close()

    # --- CAL-P086A: the cursor moves HERE, and only on completed work. ---
    #
    # Outside the try/finally on purpose: a run that died mid-phase is exactly
    # the run whose cursor must not advance, so this must execute on the
    # exception path too. `_completed_ids` will simply be short, and the
    # decision holds the line below the lowest row that never got an answer.
    _completed_ids.discard(None)
    _deferred_ids = set(_selected_ids) - _completed_ids
    stats["selected"] = len(_selected_ids)
    # #10765: `completed` stays a statement about the cursor's page (it was a
    # subset of `selected` before the head existed); the head reports its own.
    stats["completed"] = len(_completed_ids & set(_selected_ids))
    stats["head_completed"] = len(_completed_ids & _head_only_ids)
    stats["head_in_cursor_page_completed"] = len(_completed_ids & _head_in_page_ids)
    stats["deferred"] = len(_deferred_ids)
    if _targeted:
        # #6110: a targeted run never touches the shared cursor. It selected an
        # arbitrary slice of the id order, so every cursor decision below —
        # advance, hold, wrap — would be a statement about a page the sweep
        # never read.
        stats["cursor_op"] = "skipped_targeted"
        stats["cursor_value"] = None
        stats["cursor_held"] = False
        stats["targeted"] = len(_targeted)
        _log_poly_api_run(stats, _last_max_id)
        return _finish(stats)
    try:
        _cursor_op, _cursor_value = _next_gamma_cursor_decision(
            _selected_ids, _completed_ids, limit
        )
        if _cursor_op == "set":
            _rc.setex(_offset_key, 86400 * 7, str(_cursor_value))
        elif _cursor_op == "delete":
            _rc.delete(_offset_key)
        stats["cursor_op"] = _cursor_op
        stats["cursor_value"] = _cursor_value
    except Exception as e:  # a cursor we could not write is a cursor that held
        stats["errors"].append(f"cursor: {e}")
        stats["cursor_op"] = "failed"
        stats["cursor_value"] = None
    # Reported separately from `markets_checked`, per the finding: a drained
    # page and a skipped page produced the same single number before this.
    stats["cursor_held"] = bool(_deferred_ids)

    _log_poly_api_run(stats, _last_max_id)
    return _finish(stats)


async def _resolve_winners_only(limit: int = 2000):
    """Dedicated winner resolution from authoritative sources only.

    Runs independently from the full _backfill_all_winners pipeline,
    which spends most of its 14-min budget on calibration prices,
    DataGolf leaderboards, commence_time fixes, and other non-resolution
    work. This function focuses solely on setting is_winner from:
    - Moneyline repair (re-null misresolved non-moneyline)
    - Score-based resolution (moneyline, BTTS, spreads, totals, player props)
    - Kalshi per-event API settlement
    - Kalshi markets API settlement (for old events with empty per-event responses)
    - Polymarket API settlement
    - Clean resolution (pass2_guess → clean_resolution upgrade)
    - Pass 1 clean resolution (current_probability at extremes)
    """
    import time as _t

    from app.utils.event_completion import EVENT_SUSPENDED

    _start = _t.monotonic()
    stats = {}

    # #991: resolve_winners intermittently busts its 540s soft limit — the
    # cumulative phases (esp. poly_api limit=5000 + kalshi_markets limit=10000,
    # aggravated by aged backlog rows) occasionally overrun. Add an overall
    # deadline with margin: the forward-resolution phases (score/props) run first
    # and always, and the heavy backlog-draining phases early-return before the
    # wall so partial progress persists (each phase already commits). Scheduling
    # only — no re-grades (gotcha #21). Same class as #107/#969/#984.
    _DEADLINE_S = 450.0  # 90s margin under soft_time_limit=540

    def _over_budget():
        return _t.monotonic() - _start > _DEADLINE_S

    def _budget_exit(reason):
        stats["deadline_hit"] = reason
        stats["duration_seconds"] = round(_t.monotonic() - _start, 1)
        return stats

    # Phase 0: take stale scheduled events off the schedule.
    #
    # 🔴 IT WRITES `suspended`, NOT `closed` (#3780, EVENT-GRAPH-DOCTRINE §R).
    #
    # This phase reasons from a wall clock and nothing else — "still `scheduled`
    # two days after its own kickoff" — and wall-clock silence is not on the
    # ladder at all: it is the ABSENCE of every rung, and absence cannot end a
    # match. `event_completion` states the rule in as many words and CERT-752
    # applied it to the two staleness NETS on 2026-09-02 (`0ee26b71`); this
    # phase is the third writer of the same lie and was missed, because
    # `resolve_winners` has been retired from the beat since 2026-07-06 (#991)
    # so nothing it does shows up in production metrics.
    #
    # What the `closed` here cost, MEASURED on production 2026-09-06 while its
    # two siblings were already fixed: 8,282 rows inside the league page's own
    # 14-day lookback read `status='closed'` — Final to every client — with no
    # score, no StatPal end time, no ESPN id and no box score. On 25 league
    # pages EVERY visible row of "Recent Results" was one of them, so the
    # section was eight cards deep and reported not one result. `suspended`
    # renders as "No result reported" on the rail whose heading says so, and —
    # the half that is not cosmetic — `authority_may_settle` admits `suspended`
    # and refuses `closed`, so writing the terminal word here makes the row
    # PERMANENTLY unsettleable by the authority that may yet report on it.
    #
    # ⚠️ THE OLD COMMENT'S RATIONALE IS NOT PRESERVED, ON PURPOSE. It read
    # "transitioning to 'closed' makes them eligible for ESPN ID matching, score
    # backfill, and score-based winner resolution" — i.e. it wrote a
    # reader-facing status in order to move rows into another task's WHERE
    # clause. A status word is the row's own statement about itself, never a
    # work queue. The eligibility gate is `espn_sync._backfill_espn_ids`'
    # `status IN ('completed','closed')`, which is lane1's file under D39;
    # widening it to `suspended` is filed rather than done here.
    #
    # 🔴 THE WORD IS A LITERAL HERE AND THE ASSERTION IS WHAT BINDS IT.
    # `tests/test_link_loss_receipts_linkloss02.py` scans this file's SOURCE for
    # raw-SQL status writes and REFUSES a value it cannot read — a bind
    # parameter leaves it looking at `SET status = :suspended`, which it cannot
    # classify, so it fails closed. It is right to: "a scanner that drops what
    # it does not understand reports the clean zero it was built to catch."
    # Passing the constant as a bind is the tidier code and would have made this
    # line invisible to the guard that watches this exact class of write, so the
    # literal stays and the constant is asserted against it instead.
    assert EVENT_SUSPENDED == "suspended", (
        f"EVENT_SUSPENDED is now {EVENT_SUSPENDED!r} and the SQL below still "
        "writes 'suspended' as a literal — the literal exists so a source scan "
        "can read it, and this assertion exists so it cannot go stale"
    )
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                    UPDATE events
                    SET status = 'suspended'
                    WHERE status = 'scheduled'
                      AND commence_time < NOW() - INTERVAL '2 days'
                """))
            stats["stale_scheduled_fixed"] = r.rowcount
            await session.commit()
    except Exception as e:
        stats["stale_fix_error"] = str(e)[:200]

    # Phase 0b: Backfill ESPN IDs + scores for newly-eligible events
    # The stale fix above may have unlocked thousands of events that
    # now qualify for ESPN matching and score fetching.
    try:
        from app.tasks.espn_sync import _backfill_espn_ids, _backfill_box_scores

        espn_id_stats = await _backfill_espn_ids(limit=500)
        stats["espn_ids_matched"] = espn_id_stats.get("events_matched", 0)

        # #980: bounded, now that every place goes to a game ESPN is asked about.
        box_stats = await _backfill_box_scores(
            limit=200, priority_calibration=True, max_seconds=60
        )
        stats["box_scores_fetched"] = box_stats.get("fetched", 0)
    except Exception as e:
        stats["espn_backfill_error"] = str(e)[:200]

    # Moneyline repair
    try:
        async with get_task_session() as session:
            r = await session.execute(text(f"""
                    UPDATE futures_outcomes fo
                    SET is_winner = NULL, resolution_source = NULL
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'kalshi'
                      AND fo.resolution_source = 'game_score'
                      AND {_ML_REPAIR_NON_MONEYLINE_SQL}
                """), _ML_REPAIR_PARAMS)
            stats["ml_repair"] = r.rowcount
            await session.commit()
    except Exception as e:
        stats["ml_repair_error"] = str(e)[:200]

    # Phase 0c: Link unlinked Kalshi game markets to events
    # Uses market NAME ("Kansas at Arizona: Total Points") to extract team
    # names, plus ticker date parsing. Covers NCAAB, NBA, NHL, MLB.
    try:
        import re as _re
        from app.utils.prediction_market_matching import extract_game_date_from_ticker
        from datetime import timedelta

        _MATCHUP_RE = _re.compile(
            r"^(.+?)\s+(?:at|vs\.?|v)\s+(.+?)(?:\s*:\s*.+)?$", _re.IGNORECASE
        )

        async with get_task_session() as session:
            unlinked = await session.execute(
                text("""
                    SELECT fm.id, fm.external_id, fm.name
                    FROM futures_markets fm
                    WHERE fm.source = 'kalshi'
                      AND fm.event_id IS NULL
                      AND EXISTS (
                          SELECT 1 FROM futures_outcomes fo
                          WHERE fo.market_id = fm.id
                            AND fo.resolution_source = 'pass2_guess'
                      )
                      AND fm.name LIKE '%at%:%'
                    LIMIT 1000
                """),
            )
            markets_to_link = unlinked.all()

            linked = 0
            for mkt in markets_to_link:
                game_date = extract_game_date_from_ticker(mkt.external_id)
                if not game_date:
                    continue

                m = _MATCHUP_RE.match(mkt.name or "")
                if not m:
                    continue

                team_a = m.group(1).strip()
                team_b = m.group(2).strip()
                if len(team_a) < 2 or len(team_b) < 2:
                    continue

                match = await session.execute(
                    text("""
                        SELECT e.id FROM events e
                        WHERE e.commence_time BETWEEN :start AND :end
                          AND e.status IN ('completed', 'closed')
                          AND (
                              (LOWER(e.home_team_name) LIKE :ta AND LOWER(e.away_team_name) LIKE :tb)
                              OR (LOWER(e.home_team_name) LIKE :tb AND LOWER(e.away_team_name) LIKE :ta)
                          )
                        ORDER BY ABS(EXTRACT(EPOCH FROM e.commence_time - :date))
                        LIMIT 1
                    """),
                    {
                        "start": game_date - timedelta(hours=28),
                        "end": game_date + timedelta(hours=28),
                        "ta": f"%{team_a.lower()}%",
                        "tb": f"%{team_b.lower()}%",
                        "date": game_date,
                    },
                )
                event_row = match.first()
                if event_row:
                    await session.execute(
                        text(
                            "UPDATE futures_markets SET event_id = :eid WHERE id = :mid"
                        ),
                        {"eid": event_row[0], "mid": mkt.id},
                    )
                    linked += 1

            await session.commit()
            stats["kalshi_linked"] = linked
            stats["kalshi_link_candidates"] = len(markets_to_link)
    except Exception as e:
        stats["kalshi_link_error"] = str(e)[:200]

    # Score-based resolution. LAT-P154: the two resolvers share ONE candidate
    # scan — the statement is identical in both and cost 46 s per run.
    _game_scan: dict = {}
    score_stats = await _resolve_kalshi_from_scores(scan_out=_game_scan)
    spread_total_stats = await _resolve_kalshi_spread_total_from_scores(
        scan_in=_game_scan
    )
    _game_scan.clear()  # ~92K rows; don't carry them through the rest (#899)
    # #140: grade the ungraded Polymarket full-game Over/Under cohort from the
    # linked event's final score (deterministic, no Gamma API — #137 residual
    # resolution-completeness gap, not model bias).
    poly_total_stats = await _resolve_polymarket_total_from_scores()
    stats["poly_total_score"] = {
        "graded": poly_total_stats.get("graded", 0),
        "push_skip": poly_total_stats.get("push_skip", 0),
        "no_parse": poly_total_stats.get("no_parse", 0),
    }
    # #939: correct NHL spread outcomes pinned True/False by the old
    # complementary resolver (the fixed resolver above can't reach them — the
    # HAVING clause skips markets that still hold a game_score is_winner=True).
    nhl_spread_regrade_stats = await _regrade_kalshi_nhl_spread_inversions()
    stats["nhl_spread_regrade"] = {
        "checked": nhl_spread_regrade_stats.get("checked", 0),
        "flipped": nhl_spread_regrade_stats.get("flipped", 0),
        # #2352: a counter the verdict does not surface is the same problem one
        # layer up from a refusal nobody counts. `unresolved` rows keep whatever
        # they hold forever (`game_score` is not overwritable), and
        # `skipped_period` is the halftime filter — if it ever climbs, the ticker
        # predicate has stopped excluding a Kalshi period family.
        "unresolved": nhl_spread_regrade_stats.get("unresolved", 0),
        "skipped_period": nhl_spread_regrade_stats.get("skipped_period", 0),
    }
    # #945: re-grade Kalshi TOTAL game_score (same HAVING-skip staleness as the
    # spread cohort; never re-pulled). Idempotent + write-on-change.
    total_regrade_stats = await _regrade_kalshi_total_inversions()
    stats["total_regrade"] = {
        "checked": total_regrade_stats.get("checked", 0),
        "flipped": total_regrade_stats.get("flipped", 0),
    }
    # #938: clear stale settlement_sync extra winners on golf field markets here
    # (the settlement_sync block in _backfill_all_winners is starved before it
    # runs — #898). Idempotent + write-on-change.
    golf_extra_winner_stats = await _regrade_golf_extra_winners()
    stats["golf_extra_winner_regrade"] = {
        "cleared": golf_extra_winner_stats.get("cleared", 0),
    }
    player_prop_stats = await _resolve_kalshi_player_props_from_boxscore()
    total_bases_stats = await _resolve_kalshi_total_bases_from_boxscore()
    period_prop_stats = await _resolve_kalshi_period_props()
    stats["score"] = {
        "moneyline": score_stats.get("moneyline", 0),
        "btts": score_stats.get("btts", 0),
        "total": spread_total_stats.get("total", 0),
        # #5052: second-half verdicts get their OWN keys rather than folding
        # into "total", which has meant "full-game total legs" since #947 —
        # widening it in place would silently change the meaning of a number
        # already on record. The live path (`_backfill_all_winners`) surfaces
        # the whole `spread_total_stats` dict as the
        # `kalshi_spread_total_resolution` phase, so these are the receipt in
        # both entry points rather than only the retired one.
        "h2_total": spread_total_stats.get("h2_total", 0),
        "h2_spread": spread_total_stats.get("h2_spread", 0),
        "player_props": player_prop_stats.get("resolved", 0),
        "total_bases": total_bases_stats.get("resolved", 0),
        # #4923: period-bounded markets BOTH final-score resolvers declined,
        # summed because the operational question is one question — "how many
        # questions did we decline to answer from the wrong number this
        # cycle". A counter outside this dict is a counter nothing operational
        # can see (the rule `test_spread_shared_city_2352` states for
        # `skipped_period`), and this one is the whole evidence that the
        # refusal is running.
        "refused_period": (
            score_stats.get("refused_period", 0)
            + spread_total_stats.get("refused_period", 0)
        ),
    }

    # #991: forward score-resolution done — stop before the heavy backlog
    # drainers (poly_api/kalshi_markets) if we're near the wall.
    if _over_budget():
        return _budget_exit("before_polymarket_api")

    # Polymarket API settlement (concurrent condition_id lookups)
    # Queue 357: the deadline, not just the pre-phase guard above. `_over_budget()`
    # tests entry and then cannot interrupt a seven-minute call.
    poly_api_stats = await _backfill_polymarket_winners_from_api(
        limit=5000, deadline=_start + _DEADLINE_S, recency_head=True
    )
    stats["polymarket_api"] = {
        "winners": poly_api_stats.get("winners_set", 0),
        "losers": poly_api_stats.get("losers_set", 0),
        "api_miss": poly_api_stats.get("api_miss", 0),
        "prices_synced": poly_api_stats.get("prices_synced", 0),
        "skipped_dead": poly_api_stats.get("skipped_dead", 0),
    }

    # Kalshi settled events — lean winner-only scan (no snapshots/volume)
    try:
        import asyncio as _asyncio
        from app.services.kalshi_api import KalshiAPIService
        from app.tasks.redis_state import get_redis_client

        _rc2 = get_redis_client()
        _kalshi_start = _t.monotonic()
        _KALSHI_BUDGET_SECONDS = 180

        # Dynamically discover series with unresolved outcomes instead of
        # a hardcoded list. Sorted by count DESC so the biggest gaps get
        # scanned first within the time budget.
        async with get_task_session() as _ds:
            _sr = await _ds.execute(text("""
                SELECT REGEXP_REPLACE(fm.external_id, '-.*', '') AS series,
                       COUNT(*) AS n
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                WHERE fm.source = 'kalshi'
                  AND fm.status = 'resolved'
                  AND fm.external_id ~ '^KX'
                  AND NOT EXISTS (
                      SELECT 1 FROM futures_outcomes fo2
                      WHERE fo2.market_id = fo.market_id AND fo2.is_winner = true
                  )
                GROUP BY 1
                HAVING COUNT(*) >= 10
                ORDER BY 2 DESC
                LIMIT 80
            """))
            _top_series = [r[0] for r in _sr.all()]
        logger.info("resolve_winners: discovered %d series with unresolved outcomes", len(_top_series))
        settled_stats = {
            "pages": 0,
            "resolved": 0,
            "series_scanned": 0,
            # CAL-P1004: markets the venue has not called (`result` "" or
            # "scalar"). Previously graded as losses; now skipped and counted.
            "undeclared": 0,
        }
        service2 = KalshiAPIService()
        try:
            for series in _top_series:
                if _t.monotonic() - _kalshi_start > _KALSHI_BUDGET_SECONDS:
                    break
                settled_stats["series_scanned"] += 1
                ck = f"bainluck:settled_cursor:{series}"
                cursor = _rc2.get(ck)
                if cursor:
                    cursor = cursor.decode() if isinstance(cursor, bytes) else cursor
                empty_pages = 0
                for _ in range(100):
                    try:
                        events, cursor = await service2.get_events(
                            status="settled",
                            series_ticker=series,
                            with_nested_markets=True,
                            limit=200,
                            cursor=cursor,
                        )
                    except Exception:
                        break
                    settled_stats["pages"] += 1
                    if not events:
                        break
                    yes_t, no_t = [], []
                    withdraw_t: list[str] = []  # #7987
                    for ev in events:
                        for mkt in ev.get("markets") or []:
                            tk = mkt.get("ticker", "")
                            if not tk:
                                continue
                            # CAL-P1004, found from #5246. This was
                            # `rs is not None` + `rs == "yes" else no_t`, which is
                            # the two-state grade `kms.gradeable_winner` exists to
                            # replace — and the only one of this file's four Kalshi
                            # graders still carrying it. It escaped
                            # `test_kalshi_forward_capture_grade_p1004`'s scan on a
                            # NAME: that pattern is `result\w* == "yes"` and the
                            # local here was called `rs`.
                            #
                            # It is not cosmetic. `result` is the empty STRING for a
                            # market the venue has not called, and `"scalar"` for one
                            # that settles on a number — measured at 39 of 204 results
                            # on CAL-P053's sample, roughly one settled market in five.
                            # Both are `is not None`, so both went to `no_t` and were
                            # written `is_winner=false` at `api_settlement`, the top
                            # authority rung, which `is_downgrade` then protects from
                            # correction.
                            #
                            # #5246 is why it had to be fixed HERE rather than filed:
                            # this sweep now writes `current_probability = 0` beside
                            # the verdict, so an undeclared market would have had its
                            # price zeroed on the strength of a grade the venue never
                            # gave. The fix makes the consequence worse; it does not
                            # get to leave it.
                            won = kms.gradeable_winner(
                                mkt.get("status"), mkt.get("result")
                            )
                            if won is None:
                                # Counted, never silent: an absence must not be
                                # recorded as a fact (gotcha #53), and a population
                                # nobody counts is one nobody notices.
                                settled_stats["undeclared"] += 1
                                # #7987. "Counted, never silent" was the right
                                # instinct and it stopped one step short: a leg
                                # the venue answered on a NUMBER is not merely
                                # undeclared to us, it is finished, and the price
                                # it keeps is a fossil. Same shared clause as the
                                # three sibling graders.
                                if kms.settled_without_verdict(
                                    mkt.get("status"), mkt.get("result")
                                ):
                                    withdraw_t.append(tk)
                                continue
                            (yes_t if won else no_t).append(tk)
                    page_resolved = 0
                    async with get_task_session() as sess:
                        if yes_t:
                            r = await sess.execute(
                                text("""
                                UPDATE futures_outcomes fo SET is_winner=true, resolution_source='api_settlement', last_updated=NOW(),
                                """ + settled_price_set_sql(SETTLED_YES_PRICE) + """
                                WHERE fo.external_id=ANY(:t) AND (fo.resolution_source IS NULL OR fo.resolution_source IN """ + OVERWRITABLE_WINNER_SOURCES_SQL + """)
                                -- Q487: external_id is NOT unique.
                                AND """ + DUPLICATE_CONDITION_LEG_SQL + """
                            """),
                                {"t": yes_t},
                            )
                            page_resolved += r.rowcount
                        if no_t:
                            r = await sess.execute(
                                text("""
                                UPDATE futures_outcomes fo SET is_winner=false, resolution_source='api_settlement', last_updated=NOW(),
                                """ + settled_price_set_sql(SETTLED_NO_PRICE) + """
                                WHERE fo.external_id=ANY(:t) AND (fo.resolution_source IS NULL OR fo.resolution_source IN """ + OVERWRITABLE_WINNER_SOURCES_SQL + """)
                                -- Q487: external_id is NOT unique.
                                AND """ + DUPLICATE_CONDITION_LEG_SQL + """
                            """),
                                {"t": no_t},
                            )
                            page_resolved += r.rowcount
                        if withdraw_t:  # #7987
                            r = await sess.execute(
                                text(ungraded_settlement_withdraw_sql("t")),
                                {"t": withdraw_t},
                            )
                            # DELIBERATELY NOT `page_resolved`. That counter
                            # drives `empty_pages`, which ends the sweep and
                            # moves its cursor — a page that only withdrew a
                            # fossil would otherwise read as a page that graded
                            # something and reset the termination heuristic.
                            # Nothing here grades anything.
                            settled_stats["ungraded_price_withdrawn"] = (
                                settled_stats.get("ungraded_price_withdrawn", 0)
                                + (r.rowcount or 0)
                            )
                        await sess.commit()
                    settled_stats["resolved"] += page_resolved
                    if page_resolved == 0:
                        empty_pages += 1
                    else:
                        empty_pages = 0
                    if not cursor:
                        _rc2.delete(ck)
                        break
                    if empty_pages >= 3:
                        _rc2.setex(ck, 86400 * 7, cursor)
                        break
                    _rc2.setex(ck, 86400 * 7, cursor)
                    await _asyncio.sleep(0.1)
        finally:
            await service2.close()
        stats["kalshi_settled_lean"] = settled_stats
    except Exception as e:
        stats["kalshi_settled_error"] = str(e)[:200]

    # #991: skip the 10K-limit kalshi markets pagination if near the wall.
    if _over_budget():
        return _budget_exit("before_kalshi_markets")

    # Kalshi markets API pagination
    kalshi_markets_stats = await _backfill_kalshi_winners_via_markets(limit=10000)
    stats["kalshi_markets"] = {
        "winners": kalshi_markets_stats.get("winners_set", 0),
        "losers": kalshi_markets_stats.get("losers_set", 0),
        "pages": kalshi_markets_stats.get("pages", 0),
    }

    # #991: last budget gate before the clean-resolution + upgrade tail.
    if _over_budget():
        return _budget_exit("before_clean_resolution")

    # Clean resolution (Pass 1 only)
    prob_stats = await _backfill_from_current_probability()
    stats["clean_resolution"] = {
        "winners": prob_stats.get("clean_winners", 0),
        "losers": prob_stats.get("clean_losers", 0),
    }

    # Resolver-hygiene phases (Item 1). All three are cheap, idempotent, tightly
    # predicated set-based repairs that run in this dedicated resolver (NOT only in
    # the starvation-prone _backfill_all_winners tail), so they execute every cycle:
    #   (A) grade open "by <past-date>?" poly binaries whose No side is near-certain
    #   (B) collapse a multi-winner by-when date ladder to its earliest-date winner
    #   (C) clear premature guess/None winners stamped on non-resolved markets
    stats["date_passed"] = await _grade_date_passed_binaries()
    stats["bywhen_collapse"] = await _collapse_bywhen_ladder_winners()
    stats["premature_open_cleared"] = await _clear_premature_open_winners()

    # Phase 2b: upgrade pass2_guess LOSERS → clean_resolution
    # Only upgrade losers (is_winner=false) at extremes — these are
    # unambiguously correct. Winners at extremes might be wrong guesses
    # that happened to have high probability; leave them for authoritative
    # resolution (game_score, api_settlement).
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET resolution_source = 'clean_resolution'
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.status = 'resolved'
                      AND fo.resolution_source = 'pass2_guess'
                      AND fo.is_winner = false
                      AND fo.current_probability <= 0.05
                """))
            stats["guess_upgraded"] = r.rowcount
            await session.commit()
    except Exception as e:
        stats["guess_upgrade_error"] = str(e)[:200]

    stats["duration_seconds"] = round(_t.monotonic() - _start, 1)
    return stats


def _clear_backfill_running_phase() -> None:
    """Clear the ``running_phase`` latch on backfill pipeline completion (L2-105).

    ``_persist_phase_timing``/``_mark`` write ``bainluck:backfill_phase_timing``
    with ``running_phase`` set to the in-flight phase so a mid-run
    SoftTimeLimitExceeded is observable (#898). But the maintenance tail only
    ``_mark``s phases (no matching ``_end_phase``), so after a *successful*
    (or partial-budget-guard) return the blob was left with ``running_phase``
    pointing at the last marked phase — a stale latch the celery dashboard /
    cockpit read as "backfill still mid-phase" long after the task returned,
    which nearly triggered a phantom-run wait. On completion we rewrite the blob
    with ``running_phase=None`` + a ``completed_at`` stamp, preserving the
    per-phase timings. Best-effort; never breaks the task."""
    try:
        import json as _json
        from datetime import datetime as _dt, timezone as _tz

        from app.tasks.redis_state import get_redis_client

        rc = get_redis_client()
        raw = rc.get("bainluck:backfill_phase_timing")
        if not raw:
            return
        blob = _json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        blob["running_phase"] = None
        blob["completed_at"] = _dt.now(_tz.utc).isoformat()
        rc.setex("bainluck:backfill_phase_timing", 86400, _json.dumps(blob))
    except Exception:
        pass


#: #4740: WHAT EACH GUARDED PHASE COSTS, for the guards that admit it.
#:
#: `_backfill_all_winners`' admission test used to ask "is at least
#: `_BUDGET_MARGIN_S` (300s) left" before every guarded phase. That is a sound
#: question only about a phase costing LESS than the margin, and every guarded
#: phase satisfies it except `prob_and_datagolf` — measured 383.3s on the
#: 2026-09-10 03:45Z cycle, and independently ~320s in #2348. So the guard
#: could admit a phase it could not afford, and the task then died at the 840s
#: wall instead of returning.
#:
#: 2026-09-10 09:45Z is the case in point, read from
#: `bainluck:backfill_phase_timing` at the moment of death: score_resolution
#: 52.6 + kalshi_api 97.8 + kalshi_markets_api 11.4 + polymarket_api 366.3 =
#: cum 528.1, so the guard saw 311.8s left, cleared 300 BY 11.8 SECONDS,
#: admitted a ~383s phase and SoftTimeLimitExceeded'd at 09:59:01Z.
#: `polymarket_api` was not faulty — it honoured its own 540s absolute deadline,
#: stopping at 528.1s. Sentry BAINLUCK-M4 counts 16 such deaths between
#: 2026-08-27 and 2026-09-10.
#:
#: Losing the cycle also loses every counter, which is the whole of #4658's
#: ship: a throw returns NO result, so the four phases that HAD completed
#: reported nothing — `kalshi_api`'s `no_result` / `ungradeable_result` (#4604)
#: among them.
#:
#: A phase absent from this table keeps the plain margin, so the other ten
#: guard sites are unchanged by construction rather than by inspection. Same
#: single-table discipline #4658 applied to the phase stats, for the same
#: reason: the cost of a phase lives in exactly one place.
#:
#: These are floors under an OBSERVED cost, not budgets to tune. Re-measure via
#: `/api/admin/celery/dashboard` → `backfill_phase_timing`.
_PHASE_ADMISSION_COST_S = {
    "prob_and_datagolf": 400.0,  # measured 383.3s (2026-09-10 03:45Z) + headroom
}


def _phase_admission_floor(phase: str, margin_s: float) -> float:
    """The budget `phase` must have left before a guard may admit it.

    Never below `margin_s`: pricing a phase raises its bar, it never lowers the
    protection the plain margin already gave.
    """
    return max(margin_s, _PHASE_ADMISSION_COST_S.get(phase, 0.0))


async def _backfill_all_winners(dry_run: bool = False, limit: int = 5000):
    """Run all winner backfill tasks."""
    import time as _t
    import gc

    _phase_times = {}
    _pipeline_start = _t.monotonic()

    def _persist_phase_timing(running):
        # #898: persist per-phase timing to Redis at every boundary so the
        # SoftTimeLimitExceeded culprit phase is observable WITHOUT Heroku-log
        # access (the task dies before its end-of-run summary emits, and the
        # logger.info lines are unreadable from the executor sandbox / EPERM).
        # The celery dashboard surfaces this key. `running` is the in-flight
        # phase — the one consuming budget when the task dies. Best-effort;
        # never breaks the task.
        try:
            import json as _json
            from datetime import datetime as _dt, timezone as _tz
            from app.tasks.redis_state import get_redis_client

            completed = {
                k: v for k, v in _phase_times.items()
                if isinstance(v, (int, float)) and k != running
            }
            get_redis_client().setex(
                "bainluck:backfill_phase_timing",
                86400,
                _json.dumps({
                    "updated_at": _dt.now(_tz.utc).isoformat(),
                    "cumulative_s": round(_t.monotonic() - _pipeline_start, 1),
                    "running_phase": running,
                    "completed": completed,
                    "soft_time_limit_s": 840,
                }),
            )
        except Exception:
            pass

    def _start_phase(name):
        _phase_times[name] = _t.monotonic()
        # #898: log per-phase timing in REAL TIME. The task dies at the 840s
        # soft_time_limit inside a late phase, so the end-of-task _phase_times
        # summary (return dict) never emits — making the budget-consuming phase
        # invisible. Logging at each boundary means the LAST "START" with no
        # matching "END" before SoftTimeLimitExceeded names the culprit phase.
        logger.info(
            "backfill phase START %s (cum %.1fs)",
            name,
            _t.monotonic() - _pipeline_start,
        )
        _persist_phase_timing(running=name)

    def _end_phase(name):
        if name in _phase_times:
            elapsed = _t.monotonic() - _phase_times[name]
            _phase_times[name] = round(elapsed, 1)
            logger.info(
                "backfill phase END %s: %.1fs (cum %.1fs)",
                name,
                elapsed,
                _t.monotonic() - _pipeline_start,
            )
            _persist_phase_timing(running=None)

    def _mark(name):
        # #898: lightweight running-phase marker for the UNWRAPPED maintenance
        # tail (link_props onward). The 03:45Z instrumented cycle proved the task
        # gets through resolution+API (~500s, incl. kalshi_api 254.7s) and dies in
        # this tail — but `running_phase` was stuck at "link_props" because nothing
        # after it was marked. These checkpoints update running_phase so the next
        # scheduled cycle's dashboard pinpoints which maintenance phase consumes
        # the remaining budget. No control-flow change; best-effort.
        logger.info("backfill phase MARK %s (cum %.1fs)", name, _t.monotonic() - _pipeline_start)
        _persist_phase_timing(running=name)

    # #898 TIME-BUDGET GUARD: the task dies at the 840s soft_time_limit deep in
    # the maintenance tail (09:45Z cycle: ~447s resolution+API, then candlestick/
    # trade backfills overran from ~489s to the wall). When a SoftTimeLimitExceeded
    # fires mid-phase the WHOLE cycle aborts and nothing after persists. This guard
    # lets the task RETURN SUCCESS before the wall: at the later heavy checkpoints,
    # if remaining budget is under the safety margin, return a partial result so the
    # cycle COMPLETES (resolution already ran first + committed) and the skipped
    # maintenance resumes next cycle (those phases are idempotent / process the
    # still-missing set). Bounded-downside: never worse than the current full abort.
    _SOFT_LIMIT_S = 840
    # #898 (Queue #94): margin raised 120 -> 240 so the effective budget is
    # ~600s (840 - 240), leaving comfortable headroom under the 840s soft limit
    # AND the 900s hard limit. With margin 120 the effective budget was ~720s,
    # which the rotating maintenance tail (candlestick/trades + polymarket_api,
    # 131-449s) could still overrun before a guard fired. 600s guarantees the
    # early-return wins the race against SoftTimeLimitExceeded.
    # #991 (Queue #117): raised 240 -> 300 after the loop regressed to busting
    # 840s again (5 fails/24h; last good run 802.4s = only 38s headroom). The
    # winner-resolution block below (kalshi_markets_api limit=20000 +
    # polymarket_api limit=10000, the latter Gamma-throttled) previously ran with
    # NO budget guard, so a slow run overran the wall before the drain guards.
    # 300 (effective budget ~540s) + the new pre-phase guards on those two heavy
    # drainers keep the early-return ahead of SoftTimeLimitExceeded.
    _BUDGET_MARGIN_S = 300

    def _budget_left():
        return _SOFT_LIMIT_S - (_t.monotonic() - _pipeline_start)

    @asynccontextmanager
    async def _bounded_phase(name):
        _start_phase(name)
        # Even an admitted phase can run long. Leave time to unwind its
        # current transaction and return the counters for completed phases.
        deadline = asyncio.get_running_loop().time() + max(
            0.0, _budget_left() - 30.0
        )
        try:
            async with _settlement_budget(deadline):
                yield
        except _SettlementDeadline:
            _phase_times[name] = round(_t.monotonic() - _phase_times[name], 1)
            raise
        else:
            _end_phase(name)

    def _cannot_afford(phase):
        """True when `phase` cannot be admitted on the remaining budget.

        #4740. The name passed here is the same name handed to
        `_partial_result`, so the phase a guard PRICES can never drift from the
        phase it REPORTS. The pricing rule itself is
        `_phase_admission_floor` at module scope — this closure only supplies
        the budget.
        """
        return _budget_left() < _phase_admission_floor(phase, _BUDGET_MARGIN_S)

    # #4658: THE TWO RETURN PATHS NOW SHARE ONE TABLE, because they used to
    # share nothing. `_partial_result` carried status/stopped_before/elapsed/
    # phase_times and not one phase stats dict, while the full return at the
    # bottom named all 33 by hand — so every counter this task collects was
    # dropped on the guard exit.
    #
    # That exit is not the rare path, it is the ONLY path. `_SOFT_LIMIT_S -
    # _BUDGET_MARGIN_S` gives the pipeline 540s, and the measured core phases
    # alone are 757.5s (2026-09-10 03:45Z: score_resolution 41.5, kalshi_api
    # 95.3, kalshi_markets_api 11.3, polymarket_api 184.6, prob_and_datagolf
    # 383.3, link_props 41.5), so it returns `partial_budget_guard` every
    # cycle. `kalshi_api` runs BEFORE that exit: its counters were incremented
    # every run and discarded every run, which is how #4604's `no_result` /
    # `ungradeable_result` came to be unobservable — neither grader logs them,
    # and the only return that carried them is never reached.
    #
    # A phase's stats name is bound exactly where that phase assigns it, so an
    # unbound free variable IS the statement "this phase did not run" — which
    # is why absence is produced by catching NameError rather than by a flag or
    # a sentinel. There is no second place to forget to update, and a phase
    # that never ran reports nothing rather than an empty dict claiming it ran
    # and found nothing. Both returns spread `_phase_stats()`, so the drift
    # this fixes cannot reopen.
    _PHASE_STATS = (
        ("link_sports_props", lambda: link_props_stats),
        ("ml_misresolution_repair", lambda: ml_repair_stats),
        ("guess_upgrade", lambda: guess_upgrade_stats),
        ("retro_tagging", lambda: retro_stats),
        ("retro_guess_tagging", lambda: retro2_stats),
        ("commence_time_fixes", lambda: commence_stats),
        ("polymarket_group_id", lambda: group_stats),
        ("kalshi_group_id", lambda: kalshi_group_stats),
        ("null_untradeable", lambda: no_snap_stats),
        ("opening_repair", lambda: repair_stats),
        ("closing_lines", lambda: closing_stats),
        ("calibration_prices", lambda: cal_price_stats),
        ("poly_under_signflip", lambda: poly_under_stats),
        ("datagolf_premature_unresolve", lambda: datagolf_premature_stats),
        ("impossible_both_ones", lambda: both_ones_stats),
        ("both_winner_guess_flip", lambda: both_winner_stats),
        ("polymarket_api_group_id", lambda: api_group_stats),
        ("datagolf_settlement", lambda: dg_settlement_stats),
        ("datagolf_leaderboard_backfill", lambda: dg_leaderboard_stats),
        ("datagolf", lambda: datagolf_stats),
        ("golf_cross_reference", lambda: golf_cross_stats),
        ("golf_matchup_resolution", lambda: golf_matchup_stats),
        ("golf_settlement_sync", lambda: golf_sync_stats),
        ("kalshi_score_resolution", lambda: score_stats),
        ("kalshi_spread_total_resolution", lambda: spread_total_stats),
        ("polymarket_total_score_resolution", lambda: poly_total_stats),
        ("kalshi_player_props", lambda: player_prop_stats),
        ("kalshi_period_props", lambda: period_prop_stats),
        ("from_probability", lambda: prob_stats),
        ("kalshi_api", lambda: kalshi_stats),
        ("kalshi_markets_api", lambda: kalshi_markets_stats),
        ("polymarket_api", lambda: poly_api_stats),
        ("bookmaker_calibration", lambda: bookmaker_stats),
        # CERT-2465's required repair,
        # `4658-EVERY-COMPLETED-PHASE-STAT-REACHES-THE-PARTIAL-RESULT`. The first
        # version of this table was the 33 keys the FULL return happened to name,
        # which is a different set from "every phase that completed" — #4658's
        # actual acceptance. Seven producers run, finish, and were reported by
        # neither return. `total_bases_stats` is the sharpest case: it completes
        # inside `score_resolution`, BEFORE the very first guard, so the one exit
        # production takes most often dropped it.
        #
        # Four of these were already being flagged by Ruff as assigned-and-never-
        # used (`total_bases_stats`, `dg_early_stats`, `date_passed_stats`,
        # `bywhen_collapse_stats`) — the linter had been saying for some time that
        # these phases' results go nowhere, and the full return's key list was the
        # reason nobody read it as a finding.
        ("kalshi_total_bases", lambda: total_bases_stats),
        ("datagolf_early", lambda: dg_early_stats),
        ("date_passed_binaries", lambda: date_passed_stats),
        ("bywhen_ladder_collapse", lambda: bywhen_collapse_stats),
        # #5111: the four repairs mirrored out of the retired `resolve_winners`
        # path. They are listed here for the reason #4658/CERT-2465 gave: a phase
        # that runs and reports nothing is indistinguishable from a phase that
        # never ran — which is precisely how these four stayed dark for nine
        # weeks without anyone noticing. Their counters are now the evidence the
        # rails are dispatched at all, so `flipped`/`cleared` reaching the verdict
        # is part of the fix, not decoration.
        ("nhl_spread_regrade", lambda: nhl_spread_regrade_stats),
        ("total_regrade", lambda: total_regrade_stats),
        ("golf_extra_winner_regrade", lambda: golf_extra_winner_stats),
        ("premature_open_cleared", lambda: premature_open_stats),
        ("candlestick_snapshots", lambda: candlestick_stats),
        ("trade_history", lambda: trade_stats),
        ("datagolf_makecut_fix", lambda: dg_makecut_fix_stats),
    )

    def _phase_stats():
        """Every phase stats dict whose phase has actually run, in table order.

        Only NameError is swallowed, and only from the name lookup itself: any
        other exception is a real fault in a stats dict and must not be turned
        into a silently missing key by the thing whose whole job is to stop
        counters going missing.
        """
        collected = {}
        for key, read in _PHASE_STATS:
            try:
                collected[key] = read()
            except NameError:
                continue
        return collected

    def _partial_result(phase, *, interrupted=False):
        logger.warning(
            "backfill TIME-BUDGET GUARD: returning partial result %s %s "
            "(%.0fs elapsed, %.0fs left); remaining work resumes next cycle",
            "during" if interrupted else "before",
            phase,
            _t.monotonic() - _pipeline_start,
            _budget_left(),
        )
        _clear_backfill_running_phase()  # L2-105: the run has ended, drop the latch
        return {
            # Keep the receipts from the phases that ran before the guard fired.
            **_phase_stats(),
            "status": "partial_phase_deadline" if interrupted else "partial_budget_guard",
            "terminal": "partial",
            "terminal_reason": "phase_deadline" if interrupted else "budget_guard",
            **({} if interrupted else {"stopped_before": phase}),
            "pipeline_elapsed_s": round(_t.monotonic() - _pipeline_start, 1),
            "phase_times": {
                k: v for k, v in _phase_times.items()
                if isinstance(v, (int, float)) and v < 100000
            },
            # LAT-P154: which of score_resolution's six resolvers spent the
            # phase's seconds — the question the flat 397.0 s could not answer.
            "score_resolution_sub_s": dict(_score_sub),
        }

    # ========================================================================
    # AUTHORITATIVE WINNER RESOLUTION — RUNS FIRST (see issue #898)
    #
    # The expensive pre-API maintenance phases (calibration prices touching
    # ~450K rows, DataGolf 429-throttled fetches) were consuming the entire
    # 840s soft_time_limit BEFORE the Kalshi/Polymarket winner-resolution
    # phases ran, so the task SoftTimeLimitExceeded'd on every run since
    # 2026-06-08 and resolved ZERO Kalshi winners for days. Winner resolution
    # is the task's primary purpose, so it MUST run before any maintenance
    # work and is no longer at the mercy of upstream-phase timing.
    # ========================================================================
    # LAT-P154: `score_resolution` is SIX resolvers behind one timer, and the
    # phase map could only ever say "397.0 s" — which of the six owned it took
    # a separate read-only production probe to answer. These sub-timers make
    # the next regression self-locating. They are recorded separately from
    # `_phase_times` on purpose: adding them there would double-count against
    # `score_resolution` and break the `sum(phase_times) ~= pipeline_elapsed_s`
    # falsifiability the Queue-357 comment below depends on.
    _score_sub: dict = {}

    async def _timed_sub(name, coro):
        _sub_t0 = _t.monotonic()
        try:
            return await coro
        finally:
            _score_sub[name] = round(_t.monotonic() - _sub_t0, 1)
            logger.info(
                "score_resolution sub %s: %.1fs (cum %.1fs)",
                name, _score_sub[name], _t.monotonic() - _pipeline_start,
            )

    try:
        async with _bounded_phase("score_resolution"):
            # The two game-score resolvers run the SAME candidate statement; share one
            # execution of it (LAT-P154 — 46 s a cycle, measured on production).
            _game_scan: dict = {}
            score_stats = await _timed_sub(
                "game_scores", _resolve_kalshi_from_scores(scan_out=_game_scan)
            )
            spread_total_stats = await _timed_sub(
                "spread_total",
                _resolve_kalshi_spread_total_from_scores(scan_in=_game_scan),
            )
            # ~92K candidate rows; drop them before the ~14-minute maintenance tail
            # rather than carrying them into the 512MB worker's peak (#899).
            _game_scan.clear()
            # #140: grade ungraded Polymarket full-game Over/Under from linked scores.
            poly_total_stats = await _timed_sub(
                "poly_total", _resolve_polymarket_total_from_scores()
            )
            player_prop_stats = await _timed_sub(
                "player_props", _resolve_kalshi_player_props_from_boxscore()
            )
            total_bases_stats = await _timed_sub(
                "total_bases", _resolve_kalshi_total_bases_from_boxscore()
            )
            period_prop_stats = await _timed_sub(
                "period_props", _resolve_kalshi_period_props()
            )
    except _SettlementDeadline:
        return _partial_result("score_resolution", interrupted=True)

    # Authoritative API settlement — run BEFORE probability passes so API
    # results take priority over arbitrary Pass 2 picks.
    try:
        async with _bounded_phase("kalshi_api"):
            kalshi_stats = await _backfill_kalshi_winners(limit=limit, dry_run=dry_run)
    except _SettlementDeadline:
        return _partial_result("kalshi_api", interrupted=True)

    # ======================================================================
    # RESOLVER HYGIENE (#5111) — the four repairs whose ONLY caller was
    # `_resolve_winners_only`, a function reachable through exactly one task
    # (`app.tasks.resolve_winners`) whose beat entry was retired 2026-07-06
    # (#991). They last executed nine weeks before this line was written.
    #
    # WHY HERE AND NOT 200 LINES DOWN, which is where the first version of this
    # fix put them (CERT-2585's required repair,
    # `5111-DARK-REPAIRS-BEFORE-FIRST-BUDGET-EXIT`). That version called the old
    # site "the un-budget-guarded core section". It is not: five
    # `_cannot_afford` gates sit between here and there, and this function's own
    # comment above says the partial-budget return "is not the rare path, it is
    # the ONLY path". Measured on production `task-metrics` 2026-09-11: both
    # successful cycles in the trailing 24h ran long — 782.1s and 611.6s —
    # against an effective budget of `_SOFT_LIMIT_S - _BUDGET_MARGIN_S` = 540s,
    # so the cycle returns at the `bookmaker_closing` / `calibration_prices`
    # gates, BOTH of which sit above the old call site. Mirroring a dark repair
    # onto a starved line does not dispatch it; it only moves where it is dark.
    #
    # This placement is after the two forward-resolution phases whose grades
    # these four correct (`score_resolution`, `kalshi_api`) and BEFORE the first
    # budget exit — so they run unconditionally, every cycle, which is the whole
    # of #5111. They remain far above the #755 re-null (`ml_repair_stats`), the
    # ordering constraint the first version got right and this one keeps.
    #
    # COST, stated because unmetered work in this prologue is precisely how
    # #898 and Queue 357 went wrong. Measured against production 2026-09-11: the
    # two scanning rails read 14,337 (TOTAL) and 20,961 (SPREAD) `game_score`
    # rungs — the spread rail's own docstring measures its full pass at 2,678 ms
    # — and the two UPDATE-only rails have 0 and 7 candidate rows. The write
    # volume is a one-off: 4,498 TOTAL rungs disagree with a recomputation today
    # and are flipped on the first cycle, near-zero every cycle after. The block
    # is timed as its own phase so the next reader re-measures rather than
    # trusting this paragraph.
    #
    # NO SWEEP LAG, checked rather than assumed. `_clear_premature_open_winners`
    # clears guess-family winners on markets that are still open, so running it
    # before the rest of the pipeline would matter if any later phase created
    # them. None does: every guess-family writer downstream of here
    # (`_backfill_from_current_probability` -> clean_resolution/all_losers, the
    # Phase-0c retro-tagger -> pass2_guess) filters `fm.status = 'resolved'`,
    # and nothing in `app/` writes `pass3_threshold` at all — the 6 pass3 rows
    # in today's population of 7 are legacy. Verified 2026-09-11; re-check it if
    # a new soft grader lands below this line.
    # ======================================================================
    try:
        async with _bounded_phase("resolver_hygiene"):
            nhl_spread_regrade_stats = await _regrade_kalshi_nhl_spread_inversions()
            total_regrade_stats = await _regrade_kalshi_total_inversions()
            golf_extra_winner_stats = await _regrade_golf_extra_winners()
            premature_open_stats = await _clear_premature_open_winners()
    except _SettlementDeadline:
        return _partial_result("resolver_hygiene", interrupted=True)

    # #991: score_resolution + kalshi_api (the core forward resolution) have run.
    # Guard the heavy backlog drainers so a slow one can't overrun the 840s wall
    # before the drain guards below ever get a turn (early-return; idempotent
    # phases resume next cycle).
    if _cannot_afford("kalshi_markets_api"):
        return _partial_result("kalshi_markets_api")
    _start_phase("kalshi_markets_api")
    kalshi_markets_stats = await _backfill_kalshi_winners_via_markets(limit=20000)
    _end_phase("kalshi_markets_api")
    if _cannot_afford("polymarket_api"):
        return _partial_result("polymarket_api")
    _start_phase("polymarket_api")
    # Queue 357: the five consecutive SoftTimeLimitExceeded happened HERE, and
    # the phase timer is how we know — the Redis blob's last write was
    # `_start_phase("polymarket_api")` at cum 426.1s and `_end_phase` never ran,
    # so the task spent its final 414s inside this one call. Same deadline form
    # the candlestick drainer below has carried since #107.
    poly_api_stats = await _backfill_polymarket_winners_from_api(
        limit=10000,
        deadline=_pipeline_start + _SOFT_LIMIT_S - _BUDGET_MARGIN_S,
        recency_head=True,
    )
    _end_phase("polymarket_api")

    # #1152: Authoritative DataGolf leaderboard resolution MUST run BEFORE the
    # current-probability heuristic below. This call is metadata-only (no
    # DataGolf API — the live poll already stores full leaderboards), so it is
    # cheap and safe to run in the un-budget-guarded core section. The old
    # placement was in the Phase-0g tail (~line 5990), guarded by an early
    # budget return; the kalshi_api drain routinely eats the ~840s soft limit
    # before that tail is reached, so it stopped running ~2026-07-05. Meanwhile
    # the all_losers pass in _backfill_from_current_probability graded the whole
    # winner field (incl. the champion) as losers because the champion's stored
    # current_probability is a stale pre-win model prediction (e.g. 0.45%) that
    # never converged above the 0.10 all_losers ceiling. Running the leaderboard
    # resolver first sets the true champion is_winner=TRUE, so the all_losers
    # pass sees SUM(is_winner) >= 1 and skips the market. (The Phase-0g tail
    # call below is kept — idempotent — to catch markets whose truncated
    # leaderboards get API-backfilled later in the same run.)
    # Queue 357: this region — from here to `_end_phase("fix_categories")` —
    # had NO phase timer and NO budget guard. It is not small: measured 314.9s
    # on the last successful run, 40% of the pipeline, and it does not appear in
    # `phase_times` at all, which is why the recorded phases summed to 473s
    # against a 788s elapsed.
    #
    # The cost of the hole is not just an unaccounted number. Throughout those
    # ~315s the Redis phase blob still reads `running_phase: None` (last written
    # by `_end_phase("polymarket_api")`), so a death anywhere in here is
    # INVISIBLE to the exact instrument #898 built to locate a death. Naming it
    # is what makes the deadline fix above falsifiable: sum(phase_times) should
    # now approximate pipeline_elapsed_s instead of trailing it by 40%.
    if _cannot_afford("prob_and_datagolf"):
        return _partial_result("prob_and_datagolf")
    try:
        async with _bounded_phase("prob_and_datagolf"):
            dg_early_stats = await _backfill_datagolf_winners()

            # Set is_winner from current_probability (all sources, fast). Only
            # handles markets not already resolved by API settlement above.
            prob_stats = await _backfill_from_current_probability()

            # Upgrade pass2_guess LOSERS → clean_resolution where current_probability
            # reached settlement extreme. Only losers — winners at extremes might be
            # wrong guesses.
            guess_upgrade_stats = {"upgraded": 0, "errors": []}
            try:
                async with get_task_session() as session:
                    r = await session.execute(text("""
                            UPDATE futures_outcomes fo
                            SET resolution_source = 'clean_resolution'
                            FROM futures_markets fm
                            WHERE fo.market_id = fm.id
                              AND fm.status = 'resolved'
                              AND fo.resolution_source = 'pass2_guess'
                              AND fo.is_winner = false
                              AND fo.current_probability <= 0.05
                        """))
                    guess_upgrade_stats["upgraded"] = r.rowcount
                    await session.commit()
                    if r.rowcount > 0:
                        logger.info(
                            "pass2_guess upgrade: %d outcomes → clean_resolution", r.rowcount
                        )
            except Exception as e:
                guess_upgrade_stats["errors"].append(str(e))

            _winner_resolution_elapsed = round(_t.monotonic() - _pipeline_start, 1)
            logger.info(
                "Winner resolution complete in %.1fs (kalshi_api winners=%d losers=%d, "
                "kalshi_markets winners=%d losers=%d, poly winners=%d losers=%d)",
                _winner_resolution_elapsed,
                kalshi_stats.get("winners_set", 0),
                kalshi_stats.get("losers_set", 0),
                kalshi_markets_stats.get("winners_set", 0),
                kalshi_markets_stats.get("losers_set", 0),
                poly_api_stats.get("winners_set", 0),
                poly_api_stats.get("losers_set", 0),
            )

            # The authoritative-resolution phases above fetch and materialize tens of
            # thousands of Kalshi/Polymarket API objects (limits 20K + 10K + 5K). Those
            # references would otherwise persist for the rest of this ~14-min task and
            # stack on top of the maintenance phases' memory, pushing the 512MB
            # worker-background dyno (concurrency=2) into an R14/R15 OOM mid-cycle
            # (#899). Release them before maintenance begins. gc here is the same
            # "free between heavy phases" pattern used by the volume/trade backfills.
            gc.collect()

            # Phase 0-fix-categories: DataGolf markets must always be golf.
            # LLM enrichment sometimes reclassifies them (e.g. "Volvo China Open"
            # ended up as hockey, adding 3K+ golf outcomes to hockey calibration).
            try:
                async with get_task_session() as session:
                    fix_cat = await session.execute(text("""
                            UPDATE futures_markets
                            SET llm_sport_category = 'golf'
                            WHERE source = 'datagolf'
                              AND llm_sport_category != 'golf'
                        """))
                    if fix_cat.rowcount > 0:
                        await session.commit()
                        logger.info(
                            "Fixed %d DataGolf markets to golf category", fix_cat.rowcount
                        )
            except Exception as e:
                logger.warning("DataGolf category fix failed: %s", e)

            # Queue 357: `_end_phase("fix_categories")` used to sit here with NO
            # matching `_start_phase` anywhere in the file. `_end_phase` is
            # `if name in _phase_times:` — so it was a silent no-op, and `fix_categories`
            # has never once appeared in a phase map. An unpaired end is worse than no
            # timer at all: it reads, to anyone grepping, like this region was measured.
    except _SettlementDeadline:
        return _partial_result("prob_and_datagolf", interrupted=True)

    # Phase 0-link-props: Link sports prop markets to their parent game events.
    _start_phase("link_props")
    # Must run BEFORE commence_time fixes and calibration price computation so
    # that newly linked markets get authoritative Event commence_time via Part A.
    # This is the primary fix for hockey calibration (19.6pp → ~3pp MCE).
    link_props_stats = {"total_linked": 0, "errors": []}
    try:
        from app.tasks.kalshi import _link_sports_props_to_events

        link_props_stats = await _link_sports_props_to_events()
    except Exception as e:
        link_props_stats["errors"].append(str(e))
        logger.warning("Link sports props failed: %s", e)

    # #898: close the link_props timer. Without this _end_phase, _phase_times
    # ["link_props"] kept its raw monotonic START value (~1.79M s ≈ 20 days on
    # the dashboard) — a corrupt entry that made the phase map untrustworthy. Now
    # it records real elapsed. Logging/measurement-only; no control-flow change.
    _end_phase("link_props")

    # #898 (Queue #94): the candlestick + trade-history backfills below are the
    # phases the rotating "killer" most often busts the 840s wall inside (they
    # run BEFORE the first existing guard at bookmaker_closing, so the task died
    # here before any guard could fire). Guard them: if resolution + the earlier
    # maintenance already consumed the budget, early-return so the cycle COMPLETES
    # (resolution ran first + committed; these backfills are idempotent/resumable).
    # #107: run the calibration DRAIN (bookmaker calibration → closing lines →
    # calibration_probability) BEFORE candlestick_trades. candlestick is the
    # heavy budget consumer; when it ran first the drain was starved on heavy
    # cycles and never updated cal_prob (kalshi MCE actively worsened 2.02→3.10).
    # Running the drain first guarantees it executes every cycle; candlestick now
    # enriches snapshots for the NEXT cycle's drain (eventually consistent).
    if _cannot_afford("bookmaker_closing"):
        return _partial_result("bookmaker_closing")
    _mark("bookmaker_closing")
    # Pass the PIPELINE's wall, not this function's own. Its standalone budget
    # is sized against its own 1800s beat; entering here it has at most
    # `_budget_left()` of an 840s task, already spent down by resolution and the
    # earlier maintenance. Without the deadline the callee would obey a budget
    # measured from the wrong zero and take the whole task down with it.
    bookmaker_stats = await _precompute_bookmaker_calibration(
        deadline=_pipeline_start + _SOFT_LIMIT_S - _BUDGET_MARGIN_S
    )
    closing_stats = await _backfill_closing_lines()

    if _cannot_afford("calibration_prices"):
        return _partial_result("calibration_prices")
    _mark("calibration_prices")
    cal_price_stats = await _compute_calibration_prices(
        deadline=_pipeline_start + _SOFT_LIMIT_S - _BUDGET_MARGIN_S
    )

    # #137 calibration-integrity repairs — run AFTER cal-price sets cp so we
    # correct the freshly-computed values. All three are cheap set-based UPDATEs
    # and idempotent (forward-fix each cycle):
    #   Item 1  poly Under sign-flip (cp/opening flipped to the correct side)
    #   Item 2a datagolf premature resolution (un-resolve, null bogus cp)
    #   Item 2b impossible both-sides=1.0 openings (null opening + impossible cp)
    _mark("calibration_integrity_137")
    poly_under_stats = await _regrade_polymarket_under_signflip()
    datagolf_premature_stats = await _unresolve_datagolf_premature()
    both_ones_stats = await _null_impossible_both_sides_openings()
    # #997: demote the guess side of both-winner mutually-exclusive binaries.
    # Like its siblings above it is budget-guarded out on heavy cycles, so it
    # ALSO runs as a dedicated beat (correct_both_winner_guess_side).
    both_winner_stats = await _correct_both_winner_guess_side()
    # Resolver-hygiene (Item 1): mirror the date-passed grade + by-when ladder
    # collapse here too. Cheap, idempotent set-based repairs.
    #
    # #5111 CORRECTION: this comment used to add "(both also run every cycle in
    # _resolve_winners_only)", and that is false — nothing dispatches
    # `_resolve_winners_only`; its beat was retired 2026-07-06 (#991). These two
    # therefore have exactly one live call site, this one, and it sits BELOW five
    # `_cannot_afford` gates that production reaches on both of its long cycles.
    # So they are not dark like #5111's four were, but they are starved on the
    # cycles that matter, which is a different bug with the same symptom. Filed
    # separately (#5128) rather than folded into #5111's repair; do not read this
    # line as saying they run every cycle, because they do not.
    date_passed_stats = await _grade_date_passed_binaries()
    bywhen_collapse_stats = await _collapse_bywhen_ladder_winners()

    if _cannot_afford("candlestick_trades"):
        return _partial_result("candlestick_trades")
    _mark("candlestick_trades")
    # Phase 0-candlestick: Backfill hourly snapshots from Kalshi for sparse outcomes.
    # Must run BEFORE calibration price computation so Part A has richer data.
    candlestick_stats = {"snapshots_created": 0, "errors": []}
    try:
        from app.tasks.kalshi import _backfill_candlestick_snapshots

        # #898: bounded per-cycle — the 09:45Z cycle proved candlestick+trade
        # backfills (limit=500) overran from ~489s to the 840s wall (~351s, the
        # single budget consumer). They're resumable (process series/outcomes
        # still missing cal_prob/snapshots each cycle), so a smaller per-cycle
        # limit drains over more cycles while letting each cycle COMPLETE.
        # #107: pass the cycle deadline so the inner loop early-returns BEFORE the
        # soft wall (the between-unit guard above can't stop a single long call).
        candlestick_stats = await _backfill_candlestick_snapshots(
            limit=100, deadline=_pipeline_start + _SOFT_LIMIT_S - _BUDGET_MARGIN_S
        )
    except Exception as e:
        candlestick_stats["errors"].append(str(e))
        logger.warning("Candlestick backfill failed: %s", e)

    # #898 (Queue #94): re-check the budget after candlestick ran — the trade
    # history backfill is the other half of the wall-busting block. Early-return
    # here too rather than entering it with no headroom.
    if _cannot_afford("trades"):
        return _partial_result("trades")
    # Phase 0-trades: Backfill snapshots from Kalshi trade history for outcomes
    # missing calibration_probability. Creates real traded-price snapshots that
    # our 2-hour polling missed. Must run BEFORE calibration price computation.
    trade_stats = {"snapshots_created": 0, "errors": []}
    try:
        from app.tasks.kalshi import _backfill_trade_history

        trade_stats = await _backfill_trade_history(
            limit=100, deadline=_pipeline_start + _SOFT_LIMIT_S - _BUDGET_MARGIN_S
        )
    except Exception as e:
        trade_stats["errors"].append(str(e))
        logger.warning("Trade history backfill failed: %s", e)

    # Candlestick + trade-history backfills above pull API response payloads
    # into memory; release them before the calibration/DataGolf phases (#899).
    gc.collect()

    # Phase 0-pre: Fix commence_time for golf + hockey (DB-only, no API calls).
    # Must run BEFORE calibration price computation so closing lines use correct dates.
    commence_stats = {"golf": 0, "hockey": 0, "golf_error": None, "hockey_error": None}
    from app.tasks.kalshi import _fix_golf_commence_times, _fix_hockey_commence_times

    try:
        commence_stats["golf"] = await _fix_golf_commence_times()
    except Exception as e:
        commence_stats["golf_error"] = str(e)
        logger.warning("Golf commence_time fix failed: %s", e)
    try:
        commence_stats["hockey"] = await _fix_hockey_commence_times()
    except Exception as e:
        commence_stats["hockey_error"] = str(e)
        logger.warning("Hockey commence_time fix failed: %s", e)

    _mark("group_ids")
    # Phase 0a: Backfill Polymarket group_id (no API, fast)
    group_stats = await _backfill_polymarket_group_ids()

    # Phase 0b: Backfill Kalshi group_id (no API, fast)
    kalshi_group_stats = await _backfill_kalshi_group_ids()

    # Phase 0c: DISABLED — the untradeable filter was nulling opening_probability
    # on outcomes the backfill pipeline is trying to recover, causing calibration
    # to regress every run (bugs #7, #8, #12). One-time cleanup that became an
    # ongoing regression source.
    no_snap_stats = {
        "nulled_zero_snap": 0,
        "nulled_low_snap": 0,
        "nulled_no_movement": 0,
    }

    # Phase 0c-repair: Restore opening_probability from first snapshot for
    # outcomes with null opening but real snapshot data. Uses DISTINCT ON
    # for bulk performance instead of correlated subqueries.
    #
    # #4745: the earliest snapshot is not automatically an honest one. A Kalshi
    # book of bid 0.00 / ask 0.98 with no trade is an offer nobody took, not a
    # 98% chance; the live poller has refused to WRITE those since 52eee9b6
    # (2026-07-13) but this promotion kept copying the ones already stored into
    # the published curve — 34,281 legs across every family, mean published
    # 0.94, actually won ~14%. Skipping the row rather than the outcome means a
    # leg that opened on an empty book and later traded still gets its opening
    # from the first snapshot that was a real price.
    _mark("retro_repair_tagging")
    repair_stats = {"restored": 0, "errors": []}
    try:
        for _ in range(5):
            async with get_task_session() as session:
                r = await session.execute(text(PHASE_0C_REPAIR_SQL))
                await session.commit()
                if r.rowcount == 0:
                    break
                repair_stats["restored"] += r.rowcount
    except Exception as e:
        repair_stats["errors"].append(str(e))

    # Phase 0c-retrotag: Tag resolution_source on pre-existing outcomes.
    # Runs in batches of 50K (proven to work within statement timeout).
    retro_stats = {"tagged": 0, "errors": []}
    try:
        for _ in range(5):
            async with get_task_session() as session:
                r = await session.execute(text("""
                        UPDATE futures_outcomes fo
                        SET resolution_source = 'clean_resolution'
                        WHERE fo.id IN (
                            SELECT fo2.id FROM futures_outcomes fo2
                            JOIN futures_markets fm ON fo2.market_id = fm.id
                            WHERE fm.status = 'resolved'
                              AND fo2.resolution_source IS NULL
                              AND fo2.current_probability IS NOT NULL
                              AND (fo2.current_probability >= 0.95
                                   OR fo2.current_probability <= 0.05)
                            LIMIT 50000
                        )
                    """))
                await session.commit()
                if r.rowcount == 0:
                    break
                retro_stats["tagged"] += r.rowcount
                logger.info("Retro-tagging: %d tagged this batch", r.rowcount)
    except Exception as e:
        retro_stats["errors"].append(str(e))
        logger.error("Retro-tagging error: %s", e)

    # Phase 0c-retrotag2: Tag remaining untagged outcomes with midrange
    # current_probability as pass2_guess (they were resolved by Pass 2's
    # arbitrary pick from stale probabilities, not from authoritative data).
    # Also tag NULL-source LOSER outcomes as 'pass2_loser' to stop them
    # from being scanned on every cycle (88K+ outcomes were NULL-source
    # with is_winner=false, never matching retrotag2 but still scanned).
    retro2_stats = {"tagged": 0, "losers_tagged": 0, "errors": []}
    try:
        for _ in range(3):
            async with get_task_session() as session:
                r = await session.execute(text("""
                        UPDATE futures_outcomes fo
                        SET resolution_source = 'pass2_guess'
                        WHERE fo.id IN (
                            SELECT fo2.id FROM futures_outcomes fo2
                            JOIN futures_markets fm ON fo2.market_id = fm.id
                            WHERE fm.status = 'resolved'
                              AND fo2.resolution_source IS NULL
                              AND fo2.is_winner = true
                              AND (fo2.current_probability IS NULL
                                   OR (fo2.current_probability > 0.05
                                       AND fo2.current_probability < 0.95))
                            LIMIT 50000
                        )
                    """))
                await session.commit()
                if r.rowcount == 0:
                    break
                retro2_stats["tagged"] += r.rowcount
                logger.info("Retro-tagging pass2_guess: %d tagged", r.rowcount)

        # Tag NULL-source losers so they stop being scanned
        for _ in range(5):
            async with get_task_session() as session:
                r = await session.execute(text("""
                        UPDATE futures_outcomes fo
                        SET resolution_source = 'pass2_loser'
                        WHERE fo.id IN (
                            SELECT fo2.id FROM futures_outcomes fo2
                            JOIN futures_markets fm ON fo2.market_id = fm.id
                            WHERE fm.status = 'resolved'
                              AND fo2.resolution_source IS NULL
                              AND fo2.is_winner = false
                            LIMIT 100000
                        )
                    """))
                await session.commit()
                if r.rowcount == 0:
                    break
                retro2_stats["losers_tagged"] += r.rowcount
    except Exception as e:
        retro2_stats["errors"].append(str(e))

    # #107: the bookmaker_closing / closing_lines / calibration_prices drain was
    # moved AHEAD of candlestick_trades (see above) so the calibration drain runs
    # FIRST every cycle — even when candlestick later exhausts the budget. (Old
    # position here starved the drain on heavy cycles → kalshi MCE worsened.)

    if _cannot_afford("polymarket_group_api"):
        return _partial_result("polymarket_group_api")
    _mark("polymarket_group_api")
    # Phase 0f: Backfill group_id from Polymarket Gamma API (resolved events)
    api_group_stats = await _backfill_polymarket_group_ids_from_api()

    if _cannot_afford("datagolf_settlement"):
        return _partial_result("datagolf_settlement")
    _mark("datagolf_settlement")
    # Phase 0g-settlement: Resolve DataGolf outcomes from historical outrights
    # settlement data. Uses bet_outcome_numeric (1=won, 0=lost) which is more
    # authoritative than leaderboard inference. Must run BEFORE leaderboard
    # resolution so settlement data takes priority.
    dg_settlement_stats = await _resolve_golf_from_historical_outrights()

    # Phase 0g-pre: Re-fetch full leaderboards for resolved DataGolf markets
    # that still have truncated (50-player) leaderboards from the old code.
    # Must run BEFORE _backfill_datagolf_winners() so the resolution logic
    # has the full field to work with.
    dg_leaderboard_stats = await _backfill_datagolf_leaderboards()

    # Phase 0g-fix: Null out is_winner on make_cut outcomes that were
    # incorrectly resolved from truncated leaderboards. Players ranked 51-70
    # who actually made the cut were marked as losers. Re-nulling lets
    # Phase 0g re-resolve them correctly with the full leaderboard.
    dg_makecut_fix_stats = {"nulled": 0, "errors": []}
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET is_winner = NULL, resolution_source = NULL
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fm.external_id LIKE '%:make_cut'
                      AND fo.is_winner = false
                      AND fo.resolution_source = 'leaderboard'
                      AND jsonb_array_length(
                          COALESCE(fm.market_metadata->'leaderboard', '[]'::jsonb)
                      ) < 100
                """))
            dg_makecut_fix_stats["nulled"] = r.rowcount
            await session.commit()
            if r.rowcount > 0:
                logger.info(
                    "Golf make_cut fix: nulled %d wrongly-resolved outcomes", r.rowcount
                )
    except Exception as e:
        dg_makecut_fix_stats["errors"].append(str(e))

    # Phase 0g-retag: Mark DataGolf losers not on leaderboard as did_not_play.
    # These are players DataGolf predicted but who never competed. Their
    # is_winner=false is correct but they shouldn't be in calibration.
    try:
        async with get_task_session() as session:
            retag = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET resolution_source = 'did_not_play'
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fo.is_winner = false
                      AND COALESCE(fo.resolution_source, '') NOT IN
                          ('did_not_play', 'withdrew', 'datagolf_played_lost')
                      AND fm.market_metadata IS NOT NULL
                      AND fm.market_metadata->'leaderboard' IS NOT NULL
                      AND jsonb_typeof(fm.market_metadata->'leaderboard') = 'array'
                      AND NOT EXISTS (
                          SELECT 1
                          FROM jsonb_array_elements(fm.market_metadata->'leaderboard') AS lb
                          WHERE lb->>'dg_id' = SUBSTRING(fo.external_id FROM 4)
                      )
                """))
            if retag.rowcount > 0:
                await session.commit()
                logger.info(
                    "DataGolf retag: %d outcomes → did_not_play", retag.rowcount
                )
    except Exception as e:
        logger.warning("DataGolf retag failed: %s", e)

    # Phase 0g-retag2: For DataGolf markets WITHOUT a leaderboard, tag all
    # non-authoritative losers as did_not_play. Without leaderboard data we
    # can't verify who actually played. Resolution sources like 'all_losers'
    # and 'pass2_loser' are guesses — not verified against results.
    try:
        async with get_task_session() as session:
            retag2 = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET resolution_source = 'did_not_play'
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fo.is_winner = false
                      AND fo.resolution_source IN ('all_losers', 'pass2_loser')
                """))
            if retag2.rowcount > 0:
                await session.commit()
                logger.info(
                    "DataGolf retag2: %d non-authoritative losers → did_not_play",
                    retag2.rowcount,
                )
    except Exception as e:
        logger.warning("DataGolf retag2 failed: %s", e)

    # #994 recover-first: the retags above VOID every loser absent from the STORED
    # (often partial) leaderboard, deleting players who PLAYED and lost →
    # datagolf survivorship. The recovery that reclassifies them back into the
    # curve ('datagolf_played_lost') runs as its OWN beat task
    # (recover_datagolf_participation), NOT here: this backfill pipeline is
    # budget-starved (the kalshi_api phase routinely eats the ~773s soft limit
    # before Phase 0g is even reached), so a phase call would rarely execute. The
    # dedicated task is decoupled + reliably drains the ~17K DNP cohort. retag1
    # above already skips 'datagolf_played_lost' so it can't re-clobber recovered
    # rows on the next cycle.

    # Phase 0-no-pregame: Tag outcomes where we have trade snapshots but ALL
    # are post-game → proven zero pre-game trading. These outcomes have extreme
    # cal_prob (fell back to opening at 0.90+) and snapshots created by the trade
    # backfill, but none before commence_time.
    # Requires: (a) at least 1 snapshot exists (trade data was fetched)
    #           (b) zero snapshots before commence_time
    #           (c) cal_prob = extreme opening (Part A couldn't find pre-game data)
    try:
        async with get_task_session() as session:
            npt = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET resolution_source = 'no_pregame_trading'
                    FROM futures_markets fm
                    LEFT JOIN events e ON e.id = fm.event_id
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'kalshi'
                      AND fm.status = 'resolved'
                      AND fo.is_winner = false
                      AND fo.calibration_probability = fo.opening_probability
                      AND (fo.opening_probability >= 0.90 OR fo.opening_probability <= 0.10)
                      AND COALESCE(fo.resolution_source, '') NOT IN
                          ('no_pregame_trading', 'did_not_play', 'withdrew')
                      AND COALESCE(e.commence_time, fm.commence_time) IS NOT NULL
                      AND EXISTS (
                          SELECT 1 FROM futures_odds_snapshots fos
                          WHERE fos.outcome_id = fo.id
                      )
                      AND NOT EXISTS (
                          SELECT 1 FROM futures_odds_snapshots fos
                          WHERE fos.outcome_id = fo.id
                            AND fos.captured_at < COALESCE(e.commence_time, fm.commence_time)
                      )
                """))
            if npt.rowcount > 0:
                await session.commit()
                logger.info("No-pregame-trading: %d outcomes tagged", npt.rowcount)
    except Exception as e:
        logger.warning("No-pregame-trading tag failed: %s", e)

    # DataGolf leaderboard backfill above materializes full leaderboards
    # (100+ players each) across many resolved markets; release before the
    # remaining resolution passes (#899).
    gc.collect()

    if _cannot_afford("datagolf_winners"):
        return _partial_result("datagolf_winners")
    _mark("datagolf_winners")
    # Phase 0g: DataGolf resolution from leaderboard (must run BEFORE generic
    # passes so Pass 3 doesn't overwrite with incorrect model-prediction logic)
    datagolf_stats = await _backfill_datagolf_winners()

    # Phase 0h: Kalshi golf cross-reference — uses DataGolf leaderboard to
    # resolve Kalshi golf markets where the API has purged settlement data.
    # Reuses _normalize_tournament() and _match_key() from routes/golf.py.
    golf_cross_stats = await _resolve_kalshi_golf_from_datagolf()

    # Phase 0g-matchups: Resolve Kalshi H2H and 3-ball golf markets using
    # DataGolf historical matchup data. Uses actual bet outcomes instead of
    # leaderboard position inference. Must run AFTER Phase 0h so leaderboard-
    # based resolution handles winner/top_N/make_cut first, and this handles
    # the 386 remaining H2H/3-ball markets.
    if _cannot_afford("golf_matchups"):
        return _partial_result("golf_matchups")
    _mark("golf_matchups")
    golf_matchup_stats = await _resolve_golf_matchups_from_datagolf()

    # Phase 0i: Sync is_winner from settled current_probability for golf.
    # Golf outcomes with current_prob at extremes have correct settlement
    # values, but is_winner was corrupted by the reset. Trust the settlement.
    golf_sync_stats = {"synced": 0, "errors": []}
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET is_winner = (fo.current_probability >= 0.95), resolution_source = 'settlement_sync', last_updated = NOW()
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'kalshi'
                      AND fm.llm_sport_category = 'golf'
                      AND fm.status = 'resolved'
                      AND fo.current_probability IS NOT NULL
                      AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
                      AND fo.is_winner != (fo.current_probability >= 0.95)
                      -- #938: settlement_sync trusts current_probability, but on
                      -- illiquid multi-candidate golf fields that "price" is a stale
                      -- one-sided YES-ask (e.g. 4 candidates frozen at 99% with no
                      -- bid and no trade — not a real settlement signal). It must NOT
                      -- promote a NEW winner on a market that already has an
                      -- authoritative leaderboard/API/score winner, which clobbered
                      -- DataGolf's single correct winner with stale extras (e.g. one
                      -- R3-leader market with 5 "winners"). Confirming a LOSER
                      -- (<=0.05) is always safe.
                      AND (
                          fo.current_probability <= 0.05
                          OR NOT EXISTS (
                              SELECT 1 FROM futures_outcomes fo2
                              WHERE fo2.market_id = fm.id
                                AND fo2.is_winner = true
                                AND fo2.resolution_source IN
                                    ('leaderboard', 'api_settlement', 'datagolf',
                                     'datagolf_matchup', 'game_score')
                          )
                      )
                      -- #8132: #938's guard above asks whether SOME SIBLING leg
                      -- holds an authoritative winner; it never asks what THIS
                      -- leg's own grade says. So a board the venue graded and
                      -- then purged — every leg a loser, no sibling winner to
                      -- find — passes it, and a leg frozen at 0.99 is re-crowned
                      -- as `settlement_sync`. That is tier 3, so nothing may
                      -- overwrite it afterwards: the one crowner whose mistakes
                      -- are permanent. Price is not a settlement; the venue's
                      -- own answer and the #1852 retraction both outrank it.
                      -- Its OWN source is subtracted so the pass stays
                      -- idempotent over rows it wrote itself.
                      AND COALESCE(fo.resolution_source, '') NOT IN """ + price_crown_protected_sql("settlement_sync") + """
                """))
            golf_sync_stats["synced"] = r.rowcount

            # #938 re-grade: remove the stale settlement_sync EXTRA winners that
            # were already written on top of an authoritative winner. Flip only
            # the settlement_sync extras to False; never touch the authoritative
            # winner itself (gotcha #21 — no bulk reset, the leaderboard/API/score
            # winner stays). Scoped to golf fields that have an authoritative
            # winner, so a market is never left winner-less.
            regrade = await session.execute(text("""
                    UPDATE futures_outcomes fo
                    SET is_winner = false, last_updated = NOW()
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'kalshi'
                      AND fm.llm_sport_category = 'golf'
                      AND fm.status = 'resolved'
                      AND fo.is_winner = true
                      AND fo.resolution_source = 'settlement_sync'
                      AND EXISTS (
                          SELECT 1 FROM futures_outcomes fo2
                          WHERE fo2.market_id = fm.id
                            AND fo2.is_winner = true
                            -- #845 batch 3: bespoke golf "a real authoritative/
                            -- deterministic winner exists" set — intentionally
                            -- NOT the full authority tier (golf never resolves via
                            -- box_score/scoring_plays/clob_*), so it is kept
                            -- context-specific rather than force-fit to the
                            -- ladder. Dropped the dead 'datagolf' source (never
                            -- written — resolution_source uses datagolf_settlement
                            -- / datagolf_matchup; verified absent from prod).
                            AND fo2.resolution_source IN
                                ('leaderboard', 'api_settlement',
                                 'datagolf_matchup', 'game_score')
                      )
                """))
            golf_sync_stats["regraded_extra_winners"] = regrade.rowcount
            await session.commit()
            if regrade.rowcount:
                logger.info(
                    "Golf settlement_sync re-grade (#938): cleared %d stale extra winners",
                    regrade.rowcount,
                )
    except Exception as e:
        golf_sync_stats["errors"].append(str(e))

    # Phase 1a-repair: Re-null outcomes on non-moneyline markets that were
    # incorrectly resolved by the moneyline resolver as game-winner markets.
    # See #755. The moneyline resolver processed team totals, spreads, and
    # props, setting is_winner based on who won the game instead of the
    # market-specific logic (margin, team score, player stats). Re-nulling
    # lets the correct resolvers (spread/total/player props) fix them.
    ml_repair_stats = {"nulled": 0, "errors": []}
    try:
        async with get_task_session() as session:
            r = await session.execute(text(f"""
                    UPDATE futures_outcomes fo
                    SET is_winner = NULL, resolution_source = NULL
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'kalshi'
                      AND fo.resolution_source = 'game_score'
                      AND {_ML_REPAIR_NON_MONEYLINE_SQL}
                """), _ML_REPAIR_PARAMS)
            ml_repair_stats["nulled"] = r.rowcount
            await session.commit()
            if r.rowcount > 0:
                logger.info(
                    "Moneyline misresolution repair: nulled %d outcomes", r.rowcount
                )
    except Exception as e:
        ml_repair_stats["errors"].append(str(e))

    _pre_api_elapsed = round(_t.monotonic() - _pipeline_start, 1)
    logger.info("Backfill phases 0-0i complete in %.1fs", _pre_api_elapsed)

    # NOTE (#898): Authoritative winner resolution (score-based, Kalshi API,
    # Kalshi markets API, Polymarket API, current_probability, pass2_guess
    # loser upgrade) now runs at the TOP of this function, before the
    # expensive calibration/DataGolf maintenance phases above. It used to run
    # here, last, and was starved to zero by the 840s soft time limit.

    _clear_backfill_running_phase()  # L2-105: full completion — clear the stale latch

    result = {
        # #4658: the same table `_partial_result` reads, so the two
        # return paths cannot drift apart again.
        **_phase_stats(),
        "phase_times_seconds": {
            "pre_api_phases": _pre_api_elapsed,
            **{k: v for k, v in _phase_times.items() if isinstance(v, (int, float))},
            "total": round(_t.monotonic() - _pipeline_start, 1),
        },
        # LAT-P154: the six-way split inside score_resolution.
        "score_resolution_sub_s": dict(_score_sub),
    }
    failed_phase = next(
        (
            name
            for name, phase in result.items()
            if isinstance(phase, dict) and phase.get("errors")
        ),
        None,
    )
    result["terminal"] = "partial" if failed_phase is not None else "complete"
    result["terminal_reason"] = (
        f"phase_errors:{failed_phase}"
        if failed_phase is not None
        else "backfill_phases_finished"
    )
    return result


#: CAL-P134 (#1835). One bounded slice of the per-bookmaker moneyline curve.
#:
#: TWO CHANGES FROM THE QUERY THIS REPLACES, and the first is why the old one
#: could not finish. The old shape enumerated each event's bookmakers with a
#: ``SELECT DISTINCT`` over its pre-game snapshots and then went back to
#: ``odds_snapshots`` a SECOND time, through a ``CROSS JOIN LATERAL``, to fetch
#: the last row per (event, bookmaker). That is two passes over the same rows to
#: answer one question. ``DISTINCT ON (event, bookmaker) … ORDER BY … captured_at
#: DESC`` answers it in one.
#:
#: The rewrite is EXACT, not approximate, and the difference worth checking is
#: the filter placement: the old outer pass required only ``home_win_probability
#: IS NOT NULL`` while the LATERAL additionally required ``away`` non-null and
#: both ``> 0``. A bookmaker with no row satisfying the stricter set was dropped
#: by the inner join, so hoisting the full filter up front removes exactly the
#: same bookmakers. Measured on six categories where the old form still
#: completed inside db-query's ceiling — ``basketball_euroleague``,
#: ``aussierules_afl``, ``rugbyleague_nrl``, ``soccer_england_league2``,
#: ``lacrosse_ncaa``, ``mma_mixed_martial_arts`` — the bucket rows are
#: byte-identical and the query is 3.4x to 10x faster. ``icehockey_nhl``, which
#: the old form could not finish at all, chunks to 8.8 s and totals n=8,658,
#: matching the published ``odds_api_bookmaker/icehockey_nhl`` cell exactly.
#:
#: The second change is that it takes a category and a time window, so the sweep
#: is a sum of bounded pieces rather than one unbounded scan of all history.
#: Partitioning is exact here because ``category`` is a GROUP BY key and the
#: window partitions events: per-bucket ``n``, ``winners``, ``sum_prob`` and
#: ``sum_sq_err`` are additive, and ``avg_prob`` is recomputed from the totals.
_BOOKMAKER_CHUNK_SQL = """
SELECT LEAST(FLOOR(prob * 10)::int, 9) AS bucket_idx,
       category,
       COUNT(*) AS n,
       SUM(CASE WHEN won THEN 1 ELSE 0 END) AS winners,
       SUM(prob) AS sum_prob,
       SUM((prob - CASE WHEN won THEN 1.0 ELSE 0.0 END)^2) AS sum_sq_err
FROM (
    SELECT cl.home_win_probability::float
           / NULLIF(cl.home_win_probability::float
                    + cl.away_win_probability::float, 0) AS prob,
           cl.won, cl.category
    FROM (
        SELECT DISTINCT ON (ee.id, os.bookmaker)
               os.home_win_probability, os.away_win_probability,
               (ee.home_score > ee.away_score) AS won, ee.category
        FROM (
            SELECT e.id, e.commence_time, e.home_score, e.away_score,
                   s.key AS category
            FROM events e
            JOIN sports s ON s.id = e.sport_id
            WHERE e.status IN ('completed', 'closed')
              AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
              AND e.home_score != e.away_score
              AND e.commence_time IS NOT NULL
              AND s.key = :category
              AND e.commence_time >= :lo AND e.commence_time < :hi
        ) ee
        JOIN odds_snapshots os ON os.event_id = ee.id
        WHERE os.captured_at < ee.commence_time
          AND os.home_win_probability IS NOT NULL
          AND os.away_win_probability IS NOT NULL
          AND os.home_win_probability > 0
          AND os.away_win_probability > 0
        ORDER BY ee.id, os.bookmaker, os.captured_at DESC
    ) cl
) outcomes
WHERE prob > 0.01 AND prob < 0.99
GROUP BY bucket_idx, category
"""

#: #1011. One bounded slice of the per-bookmaker SOCCER curve, graded three-way.
#:
#: ``_BOOKMAKER_CHUNK_SQL`` above reads every sport as a two-way question:
#: ``home / (home + away)``, drawn matches dropped. For a pair renormalized
#: conditional on no draw that is consistent, and it is exactly how soccer was
#: stored until release v4636. Since then the writer de-vigs over the whole
#: board (``app/utils/soccer_three_way.py`` has the contract and the evidence),
#: so a soccer snapshot's two legs leave the draw as ``1 - home - away`` and the
#: honest grade is three outcomes per reading, drawn matches IN.
#:
#: Same slice shape as the two-way statement — DISTINCT ON the last pre-kickoff
#: snapshot per (event, bookmaker), same per-outcome ``0.01 < p < 0.99`` band —
#: with these differences, each a clause of the contract:
#:
#: * soccer keys only, kickoff and capture both on or after the cutoff — a
#:   reading from before v4636 has no draw in it;
#: * ``home_score != away_score`` is gone: a draw is an outcome here — and the
#:   match must be proven to have ENDED at full time (CERT-4066), because a
#:   game winner settles on the 90-minute score and an extra-time final is not
#:   it;
#: * the draw-remainder test sits OUTSIDE the DISTINCT ON, so it judges the LAST
#:   reading. A book whose closing reading is two-way-shaped is skipped, never
#:   replaced by an earlier reading that happened to keep the draw;
#: * three rows per reading: home won, away won, drawn.
#:
#: A separate statement rather than an edit to the two-way one, because the
#: cell bank is keyed by a digest of the statement: editing the shared statement
#: would discard every banked cell of every sport and force the full walk that
#: froze the page for 33 h (#10697). This one has its own bank.
_BOOKMAKER_SOCCER_THREE_WAY_CHUNK_SQL = """
SELECT LEAST(FLOOR(prob * 10)::int, 9) AS bucket_idx,
       category,
       COUNT(*) AS n,
       SUM(CASE WHEN won THEN 1 ELSE 0 END) AS winners,
       SUM(prob) AS sum_prob,
       SUM((prob - CASE WHEN won THEN 1.0 ELSE 0.0 END)^2) AS sum_sq_err
FROM (
    SELECT tw.prob, tw.won, cl.category
    FROM (
        SELECT DISTINCT ON (ee.id, os.bookmaker)
               os.home_win_probability::float AS h,
               os.away_win_probability::float AS a,
               ee.home_score, ee.away_score, ee.category
        FROM (
            SELECT e.id, e.commence_time, e.home_score, e.away_score,
                   s.key AS category
            FROM events e
            JOIN sports s ON s.id = e.sport_id
            WHERE e.status IN ('completed', 'closed')
              AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
              AND e.commence_time IS NOT NULL
              AND s.key = :category
              AND s.key LIKE 'soccer_%'
              AND e.commence_time >= :lo AND e.commence_time < :hi
              AND e.commence_time >= :soccer_three_way_since
              AND (e.period = :soccer_regulation_period
                   OR e.box_score_data->'provider_box_evidence'
                          ->'provider_status'->>'name'
                      = :soccer_regulation_status)
        ) ee
        JOIN odds_snapshots os ON os.event_id = ee.id
        WHERE os.captured_at < ee.commence_time
          AND os.captured_at >= :soccer_three_way_since
          AND os.home_win_probability IS NOT NULL
          AND os.away_win_probability IS NOT NULL
          AND os.home_win_probability > 0
          AND os.away_win_probability > 0
        ORDER BY ee.id, os.bookmaker, os.captured_at DESC
    ) cl
    CROSS JOIN LATERAL (VALUES
        (cl.h, cl.home_score > cl.away_score),
        (cl.a, cl.away_score > cl.home_score),
        (1.0 - cl.h - cl.a, cl.home_score = cl.away_score)
    ) AS tw(prob, won)
    WHERE 1.0 - cl.h - cl.a >= :soccer_draw_residual_min
) outcomes
WHERE prob > 0.01 AND prob < 0.99
GROUP BY bucket_idx, category
"""

#: #1011. The (category, month) cells the soccer three-way walk reads. Its own
#: grid, because the shared one drops drawn matches — a soccer month whose only
#: finished match was a draw would otherwise never be read.
_BOOKMAKER_SOCCER_THREE_WAY_GRID_SQL = """
SELECT s.key AS category,
       date_trunc('month', e.commence_time) AS bucket_start
FROM events e
JOIN sports s ON s.id = e.sport_id
WHERE e.status IN ('completed', 'closed')
  AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
  AND s.key LIKE 'soccer_%'
  AND e.commence_time >= :soccer_three_way_since
GROUP BY 1, 2
ORDER BY 1, 2
"""

#: Per-slice ceiling. Deliberately far below the task's soft limit: the point is
#: that no single statement can consume the budget, so a slow slice costs a
#: split rather than the run.
_CHUNK_TIMEOUT_S = 45

#: Splitting stops here. 12 halvings of the span below take a slice under an
#: hour wide; a window that narrow and still timing out is a query bug or a lock,
#: not density, and must be reported rather than subdivided forever.
_CHUNK_MAX_DEPTH = 12
_CHUNK_MIN_SPAN_S = 3600.0

#: The TRAVERSAL budget. ``_CHUNK_TIMEOUT_S`` bounds one STATEMENT; until this
#: constant nothing bounded the WALK, and the two are not the same bound.
#:
#: A calendar month is ~2.68 Ms, so halving to a ``_CHUNK_MIN_SPAN_S`` floor
#: bottoms out at depth 10 (2.68 Ms / 2^10 = 2,615 s <= 3,600 s), which is
#: 1,024 leaves under 2,047 timed nodes. One irreducible month therefore costs
#: 2,047 x 45 s ~= 92 ks of querying inside an 1,800 s task: the task is
#: soft-killed mid-traversal on every cycle, the Redis key is never written,
#: the 24 h TTL lapses, and the publish outage this function exists to end
#: persists while the database is loaded for nothing.
#:
#: The kill was always SAFE — the single ``setex`` happens after every slice
#: lands, so nothing partial is ever published — but safe is not the same as
#: diagnosed. A soft kill raises ``SoftTimeLimitExceeded`` out of this function
#: before the terminal contract can be written, so the one run that knows what
#: went wrong is the one run that never gets to say. This budget converts that
#: silent kill into a reported ``failed`` terminal naming the unrun cells.
#:
#: Sized against the 1,800 s soft limit with a 180 s margin: the longest
#: uninterrupted operation past the final check is one 45 s statement, and the
#: aggregate-and-publish tail after the walk is a single ``setex``.
_TRAVERSAL_BUDGET_S = 1620.0  # soft_time_limit=1800, keep a 180s margin

#: #1479 — the name this sweep's backends carry in ``pg_stat_activity``. Inside
#: ``db_session_identity``'s 29-character task field, so it is never cut short.
_BOOKMAKER_SESSION_TASK = "bookmaker_calibration"

def _add_month(dt: datetime) -> datetime:
    """The exclusive upper edge of ``dt``'s calendar month.

    The grid cell is a calendar month, so the edge has to be one too — adding a
    fixed 30 days would leave a one-to-three-day gap in every long month, and a
    gap in a partition of the event set is silently dropped population rather
    than a visible failure. There is no dateutil in this tree.
    """
    return (datetime(dt.year + 1, 1, 1, tzinfo=dt.tzinfo) if dt.month == 12
            else datetime(dt.year, dt.month + 1, 1, tzinfo=dt.tzinfo))


# #10697 — THE CELL BANK. The traversal budget made a slow walk REPORT instead
# of dying, but it still threw away every cell it had landed: each run started
# again at `americanfootball_*`, so once the full walk cost more than 1,620 s no
# run could ever finish. From 10/08 21:16Z every run stopped at the budget with
# 92 chunks landed and the first unrun cell `basketball_wnba 2026-09`; the key's
# 24 h TTL lapsed and `/api/calibration` froze for 33 h behind the
# `bookmaker_curve_key_absent` refusal. The walk's cost tracks database read
# speed, which this task does not control, so the fix is that a landed cell is
# kept: the next run carries it and spends its wall on what is still missing.
#
# What may be carried, and for how long, is the honesty question:
#
# * Only a SETTLED month — one that ended `_BOOKMAKER_BANK_SETTLE_S` ago. Its
#   events finished and its pre-game snapshots stopped arriving, so a re-read
#   returns the same rows unless a late score correction lands. An open month
#   is read fresh on every run.
# * For at most `_BOOKMAKER_BANK_MAX_AGE_S`. Past that the cell is missing
#   again and the run must re-read it before it may publish, which bounds how
#   late a correction can reach the curve. Runs with wall to spare re-read
#   cells older than `_BOOKMAKER_BANK_REFRESH_AFTER_S`, oldest first, so the
#   bank does not age out in one block.
#
# The fail-closed contract is unchanged: the key is written only when EVERY
# grid cell is covered by a read from this run or a carried one inside its age.
# The bank lives in Redis (`allkeys-lru`), so an eviction costs convergence
# time, never correctness — an empty bank is exactly the old full walk. Its key
# carries a digest of `_BOOKMAKER_CHUNK_SQL`, so a changed statement can never
# be answered from rows the old one produced.
_BOOKMAKER_BANK_SETTLE_S = 14 * 86400
_BOOKMAKER_BANK_MAX_AGE_S = 48 * 3600
_BOOKMAKER_BANK_REFRESH_AFTER_S = 24 * 3600
#: The hash outlives its oldest usable entry so a few failed runs do not drop
#: it; entries are judged by their own `banked_at`, never by this TTL.
_BOOKMAKER_BANK_TTL_S = 7 * 86400
_BOOKMAKER_BANK_KEY = (
    "bainluck:bookmaker_calibration:cell_bank:"
    + __import__("hashlib").sha1(_BOOKMAKER_CHUNK_SQL.encode()).hexdigest()[:12]
)
#: #1011: the soccer three-way cells bank under their OWN statement's digest, so
#: a two-way soccer cell can never be carried into the three-way curve, and the
#: soccer statement can change without discarding the shared bank.
_BOOKMAKER_SOCCER_BANK_KEY = (
    "bainluck:bookmaker_calibration:cell_bank:"
    + __import__("hashlib").sha1(
        _BOOKMAKER_SOCCER_THREE_WAY_CHUNK_SQL.encode()).hexdigest()[:12]
)


def _bookmaker_cell_key(category: str, lo: datetime) -> str:
    return f"{category}|{lo.isoformat()}"


def _bookmaker_cell_settled(lo: datetime, now_ts: float) -> bool:
    """Has this calendar-month cell been over long enough to carry?"""
    return _add_month(lo).timestamp() + _BOOKMAKER_BANK_SETTLE_S <= now_ts


def _bookmaker_row_tuple(r) -> tuple:
    """A chunk row as plain data, the shape the bank stores and the fold reads."""
    return (int(r.bucket_idx), str(r.category), int(r.n), int(r.winners),
            float(r.sum_prob), float(r.sum_sq_err))


def _read_bookmaker_bank(client, now_ts: float,
                         bank_key: str = _BOOKMAKER_BANK_KEY,
                         ) -> dict[str, tuple[float, list]]:
    """Banked cells still inside their age bound, as ``{key: (banked_at, rows)}``.

    An entry that does not parse, or whose ``banked_at`` is in the future by
    more than a minute of clock skew, is dropped rather than trusted: the cost
    of dropping one is a re-read, the cost of trusting one is a wrong curve.
    """
    import json as _json

    out: dict[str, tuple[float, list]] = {}
    for k, v in (client.hgetall(bank_key) or {}).items():
        try:
            key = k.decode() if isinstance(k, bytes) else str(k)
            entry = _json.loads(v.decode() if isinstance(v, bytes) else v)
            banked_at = float(entry["banked_at"])
            rows = [tuple(r) for r in entry["rows"]]
            if any(len(r) != 6 for r in rows):
                continue
        except Exception:
            continue
        age = now_ts - banked_at
        if -60.0 <= age <= _BOOKMAKER_BANK_MAX_AGE_S:
            out[key] = (banked_at, rows)
    return out


async def _precompute_bookmaker_calibration(deadline: float | None = None):
    """Precompute per-bookmaker moneyline calibration and cache in Redis.

    ``deadline`` is an absolute ``time.monotonic()`` stamp from a caller that
    owns a shorter wall than this function's own. It has two callers with two
    different zeros — the standalone ``precompute_bookmaker_calibration`` beat
    (soft limit 1,800 s, measured from entry) and the ``backfill_winners``
    ``bookmaker_closing`` phase (soft limit 840 s, measured from a pipeline
    start that is already several minutes old by the time this runs) — so the
    zero cannot be inferred here. Passing it is how the phase caller says so;
    ``_effective_stop_at`` then takes the earlier of the two. A budget measured
    from the wrong zero is not a budget, it is a duration.

    Each bookmaker's closing moneyline (last pre-game snapshot) paired with
    the game outcome. Resolution is free (home_score > away_score). Devigged
    via home_prob / (home_prob + away_prob). Results stored as aggregated
    calibration buckets in Redis for the calibration endpoint to read.

    #1011: soccer is ALSO walked a second way — graded three-way (home, draw,
    away; drawn matches in) from readings taken since release v4636, under its
    own statement and bank (``_BOOKMAKER_SOCCER_THREE_WAY_CHUNK_SQL``). Those
    buckets carry the contract stamp; the curve reader publishes a soccer bucket
    only with it, so the two-way soccer rows above are written and never shown.

    CAL-P134 (#1835) — THE SWEEP IS BOUNDED NOW, AND IT FAILS CLOSED.

    Until CAL-P134 this was ONE statement over all of history with no bound in
    either dimension, re-run from scratch every six hours. It stopped finishing
    inside the task's 600 s soft limit, the Redis key aged out of its 24 h TTL,
    and ``/api/calibration`` went 23 hours without publishing because the reader
    turned the missing key into a candidate short by ~96K outcomes that the
    population gate then rightly refused. Deploying more read-side work could
    never have fixed that; only the writer could.

    Two changes, and neither moves a published number:

    * the statement is a single pass (see ``_BOOKMAKER_CHUNK_SQL``), measured
      3.4x-10x faster on every category where the old form still completed, with
      byte-identical bucket rows;
    * it runs per (category, time window) with a 45 s per-statement ceiling and
      splits a window that times out, so the run is a sum of bounded pieces.

    And the part that matters more than the speed: **if any slice is
    irreducible, the Redis key is NOT written and the terminal is ``failed``.**
    A partial curve is not a smaller version of the right answer, it is exactly
    the shape that caused the outage — the reader publishes whatever the key
    holds, and a short key produces a silent non-publish rather than a visible
    absence. Writing nothing keeps the absence loud.

    #1835 — this function returns TERMINAL TRUTH, and it must keep doing so.

    Until CAL-P051 the summary was ``{"bookmakers", "data_points", "errors"}``
    with no terminal, so ``task_verdict`` could only classify it as a
    non-authoritative ``unknown`` — i.e. "it returned" was recorded as "it
    worked". That is the exact false-GREEN shape Queue 300H exists to kill, and
    here it hid a total production outage: the reader publishes nothing when the
    Redis key is missing, so ``odds_api_bookmaker`` — the per-bookmaker
    moneyline curve, which dominates Odds API volume — was **absent from the
    live ``/api/calibration`` payload** with no source, no log and no alarm.

    Three different causes produce that same silence (writer starved, key
    expired, read threw), which is why the terminal is emitted here at the
    producer rather than inferred at the consumer: only this function knows
    which of them happened.

    The vocabulary is ``app.utils.task_verdict``'s:

    * ``complete``  — rows computed AND the Redis key written. The only GREEN.
    * ``no_work``   — the query succeeded and returned ZERO rows. Not a crash,
      but an empty curve cannot vouch for this task's health (gotcha #53: an
      empty result is a response shape, not a fact).
    * ``failed``    — the query raised, or the Redis write raised. Note the
      Redis case in particular: the buckets were computed correctly and then
      never landed, so counting it as success would report work that no reader
      can see.
    """
    import json as _json
    import time as _time

    from app.tasks.redis_state import get_redis_client

    _t0 = _time.monotonic()
    _stop_at = _effective_stop_at(_t0, _TRAVERSAL_BUDGET_S, deadline)

    stats = {
        "bookmakers": 0,
        "data_points": 0,
        "errors": [],
        # Pessimistic default: if any path below returns without setting this,
        # the run reads NOT-GREEN rather than inheriting a success it did not
        # earn. A terminal that has to be set to fail is a terminal that fails
        # open, which is how this defect stayed invisible.
        "terminal": "failed",
        "published": False,
    }

    try:
        chunks_done = 0
        chunks_failed: list[str] = []
        # Kept apart from `chunks_failed` deliberately. Both fail closed, but
        # they are different diagnoses and the repair differs: `irreducible`
        # means one window will not answer however narrow it gets (a query bug
        # or a lock), `unrun` means the walk simply ran out of wall. Pooling
        # them would report a database problem every time the task was merely
        # too slow, which is the reading that sends the next session hunting
        # the wrong defect.
        chunks_unrun: list[str] = []
        # #10697: rows per (category, month) cell — landed this run or carried
        # from the bank — folded into buckets only after the walk. Per CELL,
        # not per chunk, because a cell is the unit the bank can vouch for: a
        # cell whose split halves did not all land is not a cell.
        cell_rows: dict[str, list] = {}
        bank_stats = {"read": "skipped", "carried": 0, "banked": 0,
                      "refreshed": 0, "write_errors": 0}
        stats["bank"] = bank_stats
        now_ts = _time.time()
        bank: dict[str, tuple[float, list]] = {}
        soccer_bank: dict[str, tuple[float, list]] = {}
        bank_client = None
        try:
            bank_client = get_redis_client()
            bank = _read_bookmaker_bank(bank_client, now_ts)
            soccer_bank = _read_bookmaker_bank(
                bank_client, now_ts, _BOOKMAKER_SOCCER_BANK_KEY)
            bank_stats["read"] = "ok"
        except Exception as e:
            # The bank only saves wall; without it the run is the full walk it
            # always was, so a Redis fault here is recorded, not raised.
            bank_stats["read"] = f"error: {e.__class__.__name__}"
            logger.warning("Bookmaker calibration: cell bank unreadable (%s) — "
                           "walking every cell (#10697)", e)

        def _bank_cell(key: str, rows: list,
                       bank_key: str = _BOOKMAKER_BANK_KEY) -> None:
            if bank_client is None:
                return
            try:
                bank_client.hset(bank_key, key, _json.dumps(
                    {"banked_at": _time.time(), "rows": rows}))
                bank_client.expire(bank_key, _BOOKMAKER_BANK_TTL_S)
                bank_stats["banked"] += 1
            except Exception as e:
                bank_stats["write_errors"] += 1
                if bank_stats["write_errors"] == 1:
                    logger.warning("Bookmaker calibration: cell bank write "
                                   "failed (%s) — this run still publishes on "
                                   "its own reads (#10697)", e)

        from app.tasks.calibration_main_build import run_owner
        from app.utils.durable_state import generation_for

        identity = {
            "task": _BOOKMAKER_SESSION_TASK,
            "run_generation": generation_for(datetime.now(timezone.utc)),
            "owner": run_owner(),
        }

        async with get_task_session() as session:
            # #1479 — EVERY READ ENDS ITS TRANSACTION ONCE ITS ROWS ARE IN HAND.
            # Until this, nothing on the success path ended one: the grid, every
            # landed slice and the soccer grid shared the transaction the first
            # SELECT opened, and only `get_task_session`'s exit — after the walk,
            # the bank writes and the publish — committed it. Only a timed-out
            # slice rolled back. So a healthy walk held one snapshot for up to the
            # whole traversal budget. Each read now commits as soon as `.all()`
            # has materialized it, so no transaction outlives the statement it was
            # opened for, and a commit that fails raises into the fail-closed
            # terminal below like any other non-timeout error.
            #
            # The tag is `set_config(..., is_local)`, so it ends with each
            # transaction as well and is re-armed at the start of every one.
            #
            # So does `SET LOCAL statement_timeout`, and that is the trap these
            # commits open. In the one shared transaction the soccer grid ran
            # under the 45 s bound the last landed chunk had armed; once that
            # chunk commits, a read that does not arm its own runs under the
            # connection's resting bound (30 minutes) instead — silently. So a
            # bounded read names its bound here, and it is armed FIRST: the tag
            # and the read both run under it.
            async def _begin_read(statement_timeout_s: int | None = None) -> None:
                if statement_timeout_s is not None:
                    await session.execute(text(
                        f"SET LOCAL statement_timeout = '{statement_timeout_s}s'"))
                await tag_task_session(session, **identity)

            async def _end_read() -> None:
                await session.commit()

            # The grid comes from where the events ACTUALLY are, not from a
            # fixed span. Starting each category at one wide window and halving
            # into its dense region costs a full 45 s timeout PER LEVEL on the
            # way down — about six of them for a busy sport, which is most of
            # the soft limit spent locating data we could have asked for. This
            # one cheap GROUP BY (measured 2.2 s) yields only the
            # (category, month) cells that contain eligible events, so an empty
            # span is never queried at all and a dense cell starts one halving
            # away from its answer.
            #
            # No bound is armed: the grid was always the walk's first statement,
            # so it has only ever run under the connection's resting bound, and
            # this change neither widens nor tightens that.
            await _begin_read()
            grid = (await session.execute(text("""
                SELECT s.key AS category,
                       date_trunc('month', e.commence_time) AS bucket_start
                FROM events e
                JOIN sports s ON s.id = e.sport_id
                WHERE e.status IN ('completed', 'closed')
                  AND e.home_score IS NOT NULL AND e.away_score IS NOT NULL
                  AND e.home_score != e.away_score
                  AND e.commence_time IS NOT NULL
                GROUP BY 1, 2
                ORDER BY 1, 2
            """))).all()
            await _end_read()

            async def _slice(category, lo, hi, sink, unrun, failed, depth=0,
                             sql=_BOOKMAKER_CHUNK_SQL, params=None):
                """One bounded slice, or a SPLIT. Returns True when it landed.

                Adaptive rather than a fixed grid because snapshot density is
                not uniform in either dimension: NHL's whole population sits in
                one four-month window, and a grid tuned for it starves MLB. The
                split-on-timeout discipline is the rail's, applied to a writer.
                """
                nonlocal chunks_done
                # Checked at the TOP, which is the one place that covers both
                # ways this function spends the wall: issuing a statement, and
                # recursing after one timed out. A check sited only at the call
                # in the grid loop would bound the number of CELLS and leave the
                # 2,047-node fan-out inside a single cell unbounded, which is
                # the shape that actually consumes the task.
                if _time.monotonic() >= _stop_at:
                    unrun.append(
                        f"{category} {lo.date()}..{hi.date()} unrun at depth "
                        f"{depth}")
                    return False
                try:
                    await _begin_read(_CHUNK_TIMEOUT_S)
                    rows = (await session.execute(
                        text(sql),
                        {**(params or {}),
                         "category": category, "lo": lo, "hi": hi})).all()
                except Exception as exc:
                    await session.rollback()
                    if not _is_statement_timeout(exc):
                        raise
                    span = (hi - lo).total_seconds()
                    if depth >= _CHUNK_MAX_DEPTH or span <= _CHUNK_MIN_SPAN_S:
                        failed.append(
                            f"{category} {lo.date()}..{hi.date()} irreducible "
                            f"at depth {depth}")
                        return False
                    mid = lo + (hi - lo) / 2
                    a = await _slice(category, lo, mid, sink, unrun, failed,
                                     depth + 1, sql=sql, params=params)
                    b = await _slice(category, mid, hi, sink, unrun, failed,
                                     depth + 1, sql=sql, params=params)
                    return a and b

                await _end_read()
                chunks_done += 1
                sink.extend(_bookmaker_row_tuple(r) for r in rows)
                return True

            # Missing cells first, open months last. The order is what makes
            # the walk converge: every settled cell this run lands is banked,
            # so a run that exhausts its wall still shortens the next one. Open
            # months are re-read every run and never carried, so walking them
            # first would let them consume the wall forever while the settled
            # backlog never moved — the 10/08-10/11 shape again.
            missing: list = []
            open_cells: list = []
            carried: list = []
            for cell in grid:
                lo = cell.bucket_start
                if lo.tzinfo is None:
                    lo = lo.replace(tzinfo=timezone.utc)
                key = _bookmaker_cell_key(cell.category, lo)
                if not _bookmaker_cell_settled(lo, now_ts):
                    open_cells.append((key, cell.category, lo))
                elif key in bank:
                    banked_at, rows = bank[key]
                    cell_rows[key] = list(rows)
                    carried.append((banked_at, key, cell.category, lo))
                else:
                    missing.append((key, cell.category, lo))
            bank_stats["carried"] = len(carried)

            for key, category, lo in missing + open_cells:
                sink: list = []
                if await _slice(category, lo, _add_month(lo), sink,
                                chunks_unrun, chunks_failed):
                    cell_rows[key] = sink
                    _bank_cell(key, sink)

            # #1011: the soccer cells graded THREE-WAY, after the two-way walk
            # and under the same fail-closed contract — a soccer cell that does
            # not land is unrun or irreducible like any other, and the key is
            # not written. Missing first, open months last, for the reason given
            # above. The two-way soccer rows the walk above still produces are
            # published by nobody: the reader keeps a soccer bucket only when it
            # carries the three-way stamp these rows are given below.
            #
            # #1479: under the 45 s chunk bound, armed here because nothing is
            # left to inherit it from — every chunk before it has committed or
            # rolled back. It is the bound this read had on every walk that
            # landed a chunk last; an all-carried, empty or failed-last walk
            # now gets it too instead of the 30-minute resting one.
            await _begin_read(_CHUNK_TIMEOUT_S)
            soccer_grid = (await session.execute(
                text(_BOOKMAKER_SOCCER_THREE_WAY_GRID_SQL),
                SOCCER_THREE_WAY_PARAMS)).all()
            await _end_read()
            soccer_cell_rows: dict[str, list] = {}
            soccer_missing: list = []
            soccer_open: list = []
            # The statement already scopes to soccer keys; the filter here is
            # the same rule restated where the cells are consumed, so a grid
            # row for any other sport can never be graded three-way.
            soccer_grid = [c for c in soccer_grid if is_soccer_key(c.category)]
            for cell in soccer_grid:
                lo = cell.bucket_start
                if lo.tzinfo is None:
                    lo = lo.replace(tzinfo=timezone.utc)
                key = _bookmaker_cell_key(cell.category, lo)
                if not _bookmaker_cell_settled(lo, now_ts):
                    soccer_open.append((key, cell.category, lo))
                elif key in soccer_bank:
                    soccer_cell_rows[key] = list(soccer_bank[key][1])
                else:
                    soccer_missing.append((key, cell.category, lo))
            for key, category, lo in soccer_missing + soccer_open:
                sink = []
                if await _slice(category, lo, _add_month(lo), sink,
                                chunks_unrun, chunks_failed,
                                sql=_BOOKMAKER_SOCCER_THREE_WAY_CHUNK_SQL,
                                params=SOCCER_THREE_WAY_PARAMS):
                    soccer_cell_rows[key] = sink
                    _bank_cell(key, sink, _BOOKMAKER_SOCCER_BANK_KEY)
            stats["soccer_three_way"] = {
                "cells": len(soccer_grid),
                "carried": len(soccer_grid) - len(soccer_missing)
                - len(soccer_open),
            }

            # Spare wall re-reads the oldest carried cells, so the bank does not
            # age out in one block 48 h after it filled. Optional work: a cell
            # that does not land here keeps its carried rows and is NOT reported
            # unrun or irreducible — it was already covered.
            if not chunks_unrun and not chunks_failed:
                for banked_at, key, category, lo in sorted(carried):
                    if now_ts - banked_at < _BOOKMAKER_BANK_REFRESH_AFTER_S:
                        break
                    if _time.monotonic() >= _stop_at:
                        break
                    sink = []
                    if await _slice(category, lo, _add_month(lo), sink, [], []):
                        cell_rows[key] = sink
                        _bank_cell(key, sink)
                        bank_stats["refreshed"] += 1

            agg: dict = {}
            for rows in cell_rows.values():
                for bucket_idx, category, n, winners, sum_prob, sum_sq_err in rows:
                    slot = agg.setdefault(
                        (bucket_idx, category),
                        {"n": 0, "winners": 0, "sum_prob": 0.0, "sum_sq_err": 0.0})
                    slot["n"] += n
                    slot["winners"] += winners
                    slot["sum_prob"] += sum_prob
                    slot["sum_sq_err"] += sum_sq_err

            # #1011: folded apart from the two-way rows — same (bucket,
            # category) keys, different question — and stamped on the way out.
            soccer_agg: dict = {}
            for rows in soccer_cell_rows.values():
                for bucket_idx, category, n, winners, sum_prob, sum_sq_err in rows:
                    slot = soccer_agg.setdefault(
                        (bucket_idx, category),
                        {"n": 0, "winners": 0, "sum_prob": 0.0, "sum_sq_err": 0.0})
                    slot["n"] += n
                    slot["winners"] += winners
                    slot["sum_prob"] += sum_prob
                    slot["sum_sq_err"] += sum_sq_err

            buckets = []
            for (bucket_idx, category), slot in sorted(agg.items(),
                                                       key=lambda kv: kv[0]):
                buckets.append(
                    {
                        "bucket_idx": bucket_idx,
                        "source": "odds_api_bookmaker",
                        "category": category,
                        "price_moved": None,
                        "n": slot["n"],
                        "winners": slot["winners"],
                        # Recomputed from the running sum rather than averaged
                        # across chunks: a mean of per-chunk means is weighted by
                        # chunk, not by row, and the chunk boundaries are chosen
                        # by how slow the database was that minute.
                        "avg_prob": slot["sum_prob"] / slot["n"],
                        "sum_prob": slot["sum_prob"],
                        "sum_sq_err": slot["sum_sq_err"],
                    }
                )
                stats["data_points"] += slot["n"]
            for (bucket_idx, category), slot in sorted(soccer_agg.items(),
                                                       key=lambda kv: kv[0]):
                buckets.append(
                    {
                        "bucket_idx": bucket_idx,
                        "source": "odds_api_bookmaker",
                        "category": category,
                        "price_moved": None,
                        "n": slot["n"],
                        "winners": slot["winners"],
                        "avg_prob": slot["sum_prob"] / slot["n"],
                        "sum_prob": slot["sum_prob"],
                        "sum_sq_err": slot["sum_sq_err"],
                        SOCCER_THREE_WAY_CONTRACT_KEY: SOCCER_THREE_WAY_CONTRACT,
                    }
                )
                stats["data_points"] += slot["n"]
            stats["soccer_three_way"]["outcomes"] = sum(
                slot["n"] for slot in soccer_agg.values())

            stats["chunks"] = chunks_done
            stats["chunks_failed"] = chunks_failed
            stats["chunks_unrun"] = chunks_unrun
            stats["budget_exhausted"] = bool(chunks_unrun)
            stats["duration_seconds"] = round(_time.monotonic() - _t0, 1)

            if chunks_unrun:
                # FAIL CLOSED for the same reason as the branch below — a curve
                # missing whatever the unrun cells held is short, and short is
                # the defect — but say the OTHER thing, because this is not a
                # database that would not answer. It is a walk that did not
                # finish, and before this branch existed it was not a report at
                # all: the task was soft-killed here and the terminal contract,
                # which is the only thing that can distinguish these states, was
                # never reached. An absence nobody can attribute is the whole
                # failure this function was rewritten to stop producing.
                stats["terminal"] = "failed"
                stats["errors"].append(
                    f"traversal budget exhausted after "
                    f"{stats['duration_seconds']}s with {len(chunks_unrun)} "
                    f"cell(s) unrun ({len(chunks_failed)} irreducible, "
                    f"{chunks_done} landed, {bank_stats['banked']} cell(s) banked "
                    f"for the next run, {bank_stats['carried']} carried); Redis "
                    f"key NOT written rather than published short: "
                    f"{'; '.join(chunks_unrun[:5])}"
                )
                logger.error(
                    "Bookmaker calibration: BUDGET EXHAUSTED after %.1fs — "
                    "%d cell(s) unrun, %d irreducible, %d landed. Key NOT "
                    "written, odds_api_bookmaker will be ABSENT rather than "
                    "shrunken (#1835): %s",
                    stats["duration_seconds"], len(chunks_unrun),
                    len(chunks_failed), chunks_done,
                    "; ".join(chunks_unrun[:5]),
                )
            elif chunks_failed:
                # FAIL CLOSED, and this is the whole point of the rewrite.
                #
                # A partial curve is not a smaller version of the right answer —
                # it is the exact defect this outage was made of. The reader
                # publishes whatever the key holds, and a key holding 8 of 89
                # sports produces a candidate that the population gate refuses,
                # which is a silent non-publish. Writing nothing keeps the
                # ABSENCE loud, which is what the terminal contract is for.
                stats["terminal"] = "failed"
                stats["errors"].append(
                    f"{len(chunks_failed)} chunk(s) irreducible; Redis key NOT "
                    f"written rather than published short: "
                    f"{'; '.join(chunks_failed[:5])}"
                )
                logger.error(
                    "Bookmaker calibration: %d/%d chunks irreducible — key NOT "
                    "written, odds_api_bookmaker will be ABSENT rather than "
                    "shrunken (#1835): %s",
                    len(chunks_failed), chunks_done + len(chunks_failed),
                    "; ".join(chunks_failed[:5]),
                )
            elif not buckets:
                # The query ran and found nothing. NOT a crash, and NOT green:
                # the reader publishes no source at all in this state, which is
                # indistinguishable from the writer never having run. Say which
                # one it was, here, where it is known.
                stats["terminal"] = "no_work"
                stats["errors"].append(
                    "query returned zero buckets — no eligible pre-game "
                    "bookmaker moneylines; the published curve will carry no "
                    "odds_api_bookmaker source"
                )
                logger.warning(
                    "Bookmaker calibration: ZERO buckets — odds_api_bookmaker "
                    "will be absent from the published payload (#1835)"
                )
            else:
                # Store in Redis (expires in 24h, refreshed every 6h).
                #
                # The TTL is deliberately left at 24h against a 6h cadence. It
                # is tempting to raise it so a starved cycle cannot make the
                # source vanish — but that trades a visible absence for an
                # invisible staleness, and a stale curve presented as current is
                # strictly worse than a missing one. The absence is what the
                # terminal above and below makes loud; the TTL stays honest.
                #
                # #8905 — DURABLE FIRST. Redis is `allkeys-lru`, and on
                # 2026-09-26 it evicted this key under 3.5 h into its 24 h TTL
                # while releases kept killing this writer, so the accuracy page
                # froze twice. The durable row is the survivor the reader falls
                # back to, bounded by the same 24 h (see
                # `precompute_calibration.BOOKMAKER_CURVE_MAX_AGE_S`), so it
                # buys survival against eviction and nothing against age.
                #
                # Unlike `calibration:main`, a failed durable write does NOT
                # skip the Redis write. There, no reader may see a volatile copy
                # the durable store does not back. Here the reader always
                # prefers Redis and consults the durable row only when the key
                # is gone, so a Redis copy ahead of the durable one is never
                # served as anything but itself — and skipping it would turn a
                # database blip into the very absence this exists to prevent.
                # It is not GREEN either: the error is recorded, so the verdict
                # reads PARTIAL, because the next eviction is now unprotected.
                from app.services.durable_snapshots import (
                    PUBLISH_STATUS_DURABLE,
                    publish_snapshot_standalone,
                )
                from app.tasks.precompute_calibration import (
                    BOOKMAKER_CURVE_DURABLE_IDENTITY,
                    BOOKMAKER_CURVE_DURABLE_SCHEMA,
                )
                from app.utils.durable_state import DurableEnvelope

                durable_stage = await publish_snapshot_standalone(
                    DurableEnvelope.build(
                        identity=BOOKMAKER_CURVE_DURABLE_IDENTITY,
                        schema_version=BOOKMAKER_CURVE_DURABLE_SCHEMA,
                        payload=buckets,
                        source="precompute_bookmaker_calibration",
                    )
                )
                stats["durable"] = durable_stage["status"]
                if durable_stage["status"] not in PUBLISH_STATUS_DURABLE:
                    stats["errors"].append(
                        f"durable survivor NOT written "
                        f"({durable_stage.get('error') or durable_stage['status']}); "
                        f"the Redis copy is unprotected against eviction"
                    )
                    logger.error(
                        "Bookmaker calibration: durable write FAILED (%s) — "
                        "writing Redis anyway; an eviction before the next run "
                        "will freeze the accuracy page (#8905)",
                        durable_stage.get("error") or durable_stage["status"],
                    )
                try:
                    redis_client = get_redis_client()
                    redis_client.setex(
                        "bainluck:bookmaker_calibration",
                        86400,
                        _json.dumps(buckets),
                    )
                    stats["bookmakers"] = len({c for _, c in agg})
                    stats["published"] = True
                    stats["terminal"] = "complete"
                except Exception as e:
                    # Computed correctly, then never landed. No reader can see
                    # this run's work, so it is a failure, not a success with a
                    # note attached.
                    stats["errors"].append(f"Redis: {e}")
                    stats["terminal"] = "failed"
                    logger.error(
                        "Bookmaker calibration: %d buckets computed but the "
                        "Redis write FAILED — source will be absent (#1835): %s",
                        len(buckets),
                        e,
                    )

    except Exception as e:
        stats["errors"].append(str(e))
        stats["terminal"] = "failed"
        logger.error("Bookmaker calibration precomputation error: %s", e)

    logger.info(
        "Bookmaker calibration: %d data points across %d sports, %d errors",
        stats["data_points"],
        stats["bookmakers"],
        len(stats["errors"]),
    )
    return stats


def _is_statement_timeout(exc: BaseException) -> bool:
    """Is this the budget guard firing, or a real error?

    Only a cancellation caused by our own ``SET LOCAL statement_timeout`` may be
    contained and moved past; anything else must propagate. Deliberately narrow
    — a catch-all here would swallow a genuine query bug as "ran out of time"
    and the part would silently do nothing forever (gotcha #45's lesson: never
    catch-all around scheduled work).
    """
    if exc.__class__.__name__.startswith("QueryCanceled"):
        return True
    text_form = str(exc).lower()
    return "statement timeout" in text_form or "querycancelederror" in text_form


# =========================================================================
# Closing-line statements (Q436 / CAL-P117)
# =========================================================================
#
# These three statements are built by module-level functions rather than
# f-strings inside the task so a test can read the SQL that ACTUALLY RUNS and
# assert the shared rule is in it. `app/utils/calibration_closing_line.py`
# carries the rule and the measurement behind it; this file is where it is
# spent. A pure-Python guard over a re-implementation of the rule would stay
# green while the statement below quietly dropped it.
#
# The Kalshi `N+` threshold arm (#167/#941/#1054) stays exactly where it was —
# it is a different guard against a different degeneracy (a settled no-bid
# quote landing BEFORE commence_time, which a boundary clamp cannot see) and
# both are needed.

# The repair below is SCOPED, and the scope is a ruling, not a convenience.
# Alex ruled `polymarket/baseball` on 2026-08-28 ("EXCLUDE NOW + FIX WRITER"):
# the miswritten Player-Props rows leave the published curve temporarily, and
# *"when the writer is repaired the rows return and the exclusion empties
# itself"*. Repairing that cell is therefore already ruled. Repairing the other
# cells is not: the same window overrun exists on ~57,000 resolved markets
# across both sources, so a source-agnostic backfill would silently move a
# large fraction of the published curve — a population change of the kind
# ruling 103 exists to put in front of Alex first. The forward fix is global
# (Parts A and C below); only the backfill is held to the ruled cell, and the
# measurement that would size the rest is parked, not dropped.
_REPAIR_SCOPE_SQL = "fm.source = 'polymarket' AND fm.llm_sport_category = 'baseball'"

_REPAIR_CURSOR_KEY = "bainluck:cal_closing_line_repair_cursor_q436"
_REPAIR_DONE = "done"


def _part_a_value_sql(archive_forecast: bool = False) -> str:
    """Part A's price: the closing line, then (OFF by default) the archive, then the opening.

    #683: with ``archive_forecast`` False this is byte-for-byte the expression
    Part A has always written, so the calibration SQL and the staged bank are
    unchanged. ``app.utils.kalshi_archive_forecast`` owns the switch and why it
    is off.
    """
    if not archive_forecast:
        return """COALESCE(
                              closing.probability,
                              CASE WHEN nc.is_threshold THEN NULL
                                   ELSE nc.opening_probability END
                          )"""
    from app.utils.kalshi_archive_forecast import archive_closing_value_sql

    return f"""COALESCE(
                              closing.probability,
                              {archive_closing_value_sql()},
                              CASE WHEN nc.is_threshold THEN NULL
                                   ELSE nc.opening_probability END
                          )"""


def _part_a_calibration_sql(
    would_churn: str, part_a_value: str, *, archive_forecast: bool = False
) -> str:
    """Part A: fill an event-linked outcome's first calibration price.

    #683: ``archive_forecast`` adds ONE lateral over the archive store's
    forecast-admitted intervals (``app.utils.kalshi_archive_forecast``). False,
    the default, emits exactly the parent SQL.
    """
    archive_lateral = ""
    if archive_forecast:
        from app.utils.kalshi_archive_forecast import archive_forecast_lateral_sql

        archive_lateral = (
            "\n                            LEFT JOIN LATERAL "
            + archive_forecast_lateral_sql(
                outcome_id="nc.outcome_id",
                boundary=closing_line_boundary_sql(
                    "nc.commence_time", "nc.resolution_date"
                ),
            )
            + " archive ON true"
        )
    return f"""
                        WITH needs_cal AS (
                            SELECT fo.id AS outcome_id, e.commence_time,
                                   fm.resolution_date,
                                   fo.opening_probability,
                                   (fm.source = 'kalshi'
                                    AND fo.name ~ '^.+:[[:space:]]*[0-9]+[+][[:space:]]*$')
                                       AS is_threshold
                            FROM futures_outcomes fo
                            JOIN futures_markets fm ON fm.id = fo.market_id
                            JOIN events e ON e.id = fm.event_id
                            WHERE fm.status = 'resolved'
                              AND fo.calibration_probability IS NULL
                              AND e.commence_time IS NOT NULL
                              AND fo.id > :cursor
                            ORDER BY fo.id
                            LIMIT :batch
                        ), upd AS (
                            UPDATE futures_outcomes fo
                            SET calibration_probability = {part_a_value}
                            FROM needs_cal nc
                            LEFT JOIN LATERAL {closing_line_lateral_sql(
                                outcome_id="nc.outcome_id",
                                boundary=closing_line_boundary_sql(
                                    "nc.commence_time", "nc.resolution_date"
                                ),
                                extra_and="AND (NOT nc.is_threshold OR fos.yes_bid > 0)",
                            )} closing ON true{archive_lateral}
                            WHERE fo.id = nc.outcome_id
                              AND {part_a_value} IS NOT NULL
                              {would_churn.format(value=part_a_value)}
                            RETURNING fo.id
                        )
                        SELECT (SELECT COUNT(*) FROM upd) AS updated,
                               (SELECT COUNT(*) FROM needs_cal) AS scanned,
                               (SELECT MAX(outcome_id) FROM needs_cal) AS max_id
                    """


def _part_c_calibration_sql() -> str:
    """Part C: re-price an event-linked outcome still parked on its opening.

    Part C is the arm that made this defect a LIVE one rather than a historical
    one. Part A fills a row once and never looks at it again, but Part C runs
    every beat over every ``cal = opening`` row and OVERWRITES it, so it kept
    promoting post-settlement quotes into the published curve while the row's
    own opening sat there, correct and ignored. That is the mechanism behind the
    forward signature CAL-P117 measured and could not explain — 1,525 of M1's
    1,739 props rows in the NEW half. How long it ran is not measured here and
    is deliberately not asserted.
    """
    return f"""
                        WITH stuck AS (
                            SELECT fo.id AS outcome_id, fo.opening_probability,
                                   e.commence_time, fm.resolution_date
                            FROM futures_outcomes fo
                            JOIN futures_markets fm ON fm.id = fo.market_id
                            JOIN events e ON e.id = fm.event_id
                            WHERE fm.status = 'resolved'
                              AND fm.event_id IS NOT NULL
                              AND e.commence_time IS NOT NULL
                              AND fo.calibration_probability IS NOT NULL
                              AND fo.opening_probability IS NOT NULL
                              AND fo.calibration_probability = fo.opening_probability
                            LIMIT 2000
                        )
                        UPDATE futures_outcomes fo
                        SET calibration_probability = ls.probability
                        FROM stuck s
                        LEFT JOIN LATERAL {closing_line_lateral_sql(
                            outcome_id="s.outcome_id",
                            boundary=closing_line_boundary_sql(
                                "s.commence_time", "s.resolution_date"
                            ),
                        )} ls ON true
                        WHERE fo.id = s.outcome_id
                          AND ls.probability IS NOT NULL
                          AND ls.probability != s.opening_probability
                    """


def _part_a_repair_sql(would_churn: str) -> str:
    """Part A-repair: re-select the closing line on rows the old rule already wrote.

    Parts A and C only ever look at a row once (A fills NULLs, C rescues
    ``cal = opening``), so fixing them forward repairs nothing already stored —
    and every affected market here is long resolved, so no future fill is coming.
    Without this the queue's ship does not exist.

    Single UPDATE, not null-then-refill: a NULL window would take these rows out
    of the published curve for however many beats it took to refill them, and the
    Part-B/Part-D fixed point (Queue 300) is a standing demonstration of what
    null-then-refill loops cost. Monotonic by construction — after the write the
    stored value IS what this statement selects, so the row cannot be a target
    again — and the cursor is persisted, so the scan drains once rather than
    re-walking the cell on every beat forever.
    """
    new_value = "COALESCE(closing.probability, nc.opening_probability)"
    return f"""
                        WITH nc AS (
                            SELECT fo.id AS outcome_id, e.commence_time,
                                   fm.resolution_date,
                                   fo.opening_probability,
                                   fo.calibration_probability AS current_cal
                            FROM futures_outcomes fo
                            JOIN futures_markets fm ON fm.id = fo.market_id
                            JOIN events e ON e.id = fm.event_id
                            WHERE fm.status = 'resolved'
                              AND {_REPAIR_SCOPE_SQL}
                              AND fo.calibration_probability IS NOT NULL
                              AND e.commence_time IS NOT NULL
                              AND fo.id > :cursor
                            ORDER BY fo.id
                            LIMIT :batch
                        ), upd AS (
                            UPDATE futures_outcomes fo
                            SET calibration_probability = {new_value}
                            FROM nc
                            LEFT JOIN LATERAL {closing_line_lateral_sql(
                                outcome_id="nc.outcome_id",
                                boundary=closing_line_boundary_sql(
                                    "nc.commence_time", "nc.resolution_date"
                                ),
                            )} closing ON true
                            WHERE fo.id = nc.outcome_id
                              AND {new_value} IS NOT NULL
                              AND {new_value} IS DISTINCT FROM nc.current_cal
                              {would_churn.format(value=new_value)}
                            RETURNING fo.id
                        )
                        SELECT (SELECT COUNT(*) FROM upd) AS updated,
                               (SELECT COUNT(*) FROM nc) AS scanned,
                               (SELECT MAX(outcome_id) FROM nc) AS max_id
                    """


async def _compute_calibration_prices(deadline: float | None = None):
    """Pre-compute calibration_probability on resolved outcomes.

    Uses the RIGHT price for calibration based on market type:
    - Part A: Event-linked markets → last eligible snapshot before the CLOSING-LINE
      BOUNDARY, which is the earlier of the event's commence_time and the market's
      own resolution_date (Q436). It is not the market's commence_time, which is
      often the listing date; and it is not the event's commence_time alone,
      because a market linked to the wrong game in a series carries a boundary a
      day after it settled and "the last snapshot before it" is then a
      post-settlement quote. `app/utils/calibration_closing_line.py` holds the
      rule, the specimen and the measurement.
    - Part A-repair: the same re-selection over rows the pre-Q436 rule already
      wrote, scoped to the cell Alex ruled on 2026-08-28. Cursor in Redis; drains
      once.
    - Part A2: Non-event markets with commence_time (golf) → last snapshot before
      the MARKET's commence_time (pre-tournament closing line). Without this,
      golf markets fall through to Part B which uses opening_captured_at and
      grabs a stale price from when the market first opened (weeks before R1).
    - Part B: Non-event markets without commence_time → first snapshot ≥1h after
      opening (settled price)
    - Part C: Event-linked outcomes still at opening_probability → last non-extreme
      snapshot before event start (rescue for sparse-snapshot event-linked markets)
    - Fallback: opening_probability

    Part C is intentionally restricted to event-linked markets. For non-event
    markets (elections, economics, entertainment), opening_probability is the
    honest calibration price — Part C would grab settlement prices and pretend
    they were predictions.

    Uses compound index (outcome_id, captured_at) for fast DISTINCT ON.
    """
    stats = {
        "reset": 0,
        "with_commence": 0,
        "without_commence": 0,
        "rescued": 0,
        "errors": [],
    }

    # #1100 SELF-LIMITING: the dedicated compute_calibration_prices task has
    # soft_time_limit=600. Before this guard the function ran every Part to
    # completion and routinely tripped SoftTimeLimitExceeded (partial work only
    # committed by luck of ordering — fragile, could net-negative). We now bound
    # the whole run with a wall-clock deadline (60s margin under the soft limit)
    # checked BETWEEN batches, and cap each batch small enough that one
    # uninterrupted statement can't overshoot the margin (the budget-guard-inner-op
    # lesson — bound the longest single op, not just loop boundaries). A run that
    # hits the deadline returns cleanly with stopped_at set (registers SUCCESS,
    # not a timeout), and the next scheduled slot resumes from the remaining NULLs
    # — monotonic progress, never restart-from-scratch (#995/#38 playbook).
    import time as _cal_time

    _cal_start = _cal_time.monotonic()
    _CAL_DEADLINE_S = 540.0  # soft_time_limit=600, keep a 60s margin
    _cal_stop_at = _effective_stop_at(_cal_start, _CAL_DEADLINE_S, deadline)
    _CAL_BATCH = 20000  # small enough that one batch stays well under the margin
    # reset_a2 only runs while this much budget remains, so its A2 refill (the very
    # next Part) always has time to run — guarantees net-positive drain per run.
    _RESET_MIN_BUDGET_S = 150.0
    stats["stopped_at"] = None

    def _cal_remaining() -> float:
        return _cal_stop_at - _cal_time.monotonic()

    async def _bound_next_statement(session, reserve_s: float = 10.0) -> int | None:
        """Cap the NEXT statement at what is actually left after reserve_s.

        Queue 300: the wall-clock deadline was checked BETWEEN batches only, so
        a single long statement could — and did — sail past it. The last
        "successful" production run finished at ``elapsed_s=598.5`` against a
        540s deadline with ``stopped_at=None``: no loop check ever fired,
        because the overshoot happened INSIDE one statement, 1.5s from the 600s
        soft limit. Bounding the loop is not bounding the work (the
        budget-guard-inner-op lesson); this bounds the longest single
        uninterrupted op, which is the thing that was overrunning.
        #16638: never impose a floor above ``remaining - reserve_s``; a 5s floor
        spends into the promised 150s refill reserve (e.g. 152s left -> 5s timeout
        leaves 147s) and fires tail queries with 2s left on the ordinary path.
        """
        budget_ms = int((_cal_remaining() - reserve_s) * 1000)
        if budget_ms <= 0:
            return None
        await session.execute(text(f"SET LOCAL statement_timeout = {budget_ms}"))
        return budget_ms

    async def _run_bounded(
        session, sql, params, part: str, *, reserve_s: float = 10.0
    ):
        """Run ONE bounded batch, containing its timeout to this Part.

        The first organic beat on the bounded version (14:18:52 UTC) proved the
        bound works and the handling did not: Part A drained 73,885 rows, Part B
        then ran out of budget and its statement_timeout fired — and because the
        cancellation propagated to the function-level handler, Parts C and D
        were skipped entirely. A budget guard that takes down the parts AFTER
        it is not a budget guard, it is a new failure mode (gotcha #42 in
        another costume). A timed-out batch now ends its own Part, records
        where it stopped, and lets the rest of the run proceed.
        """
        if _cal_remaining() <= reserve_s:
            stats["stopped_at"] = stats.get("stopped_at") or part
            return None
        try:
            armed = await _bound_next_statement(session, reserve_s=reserve_s)
            if armed is None:
                stats["stopped_at"] = stats.get("stopped_at") or part
                return None
            return await session.execute(sql, params)
        except Exception as exc:  # noqa: BLE001 — classified, then contained
            await session.rollback()
            if not _is_statement_timeout(exc):
                raise
            stats["stopped_at"] = stats.get("stopped_at") or part
            stats.setdefault("timed_out_parts", []).append(part)
            logger.info(
                "Calibration %s: out of statement budget — stopping this part, "
                "the remaining parts still get their slice",
                part,
            )
            return None

    # Part A drains its backlog fast now that the cursor reaches it, but on the
    # first runs after that unblocking it can legitimately want the entire
    # window (73,885 rows on the first one). Cap its share so A2/B/C/D always
    # get a slice and every part stays net-positive per run — the same reasoning
    # as _RESET_MIN_BUDGET_S, applied to the part that can now actually finish.
    _PART_A_BUDGET_S = min(_CAL_DEADLINE_S, max(0.0, _cal_stop_at - _cal_start)) * 0.55

    # Queue 300 — the Part-B/Part-D fixed point. Part D nulls any outcome whose
    # calibration price is just its (extreme, illiquid) opening probability.
    # Parts A and B, on the very next run, saw those same rows as NULL and
    # refilled them from opening — and Part D nulled them again. Production
    # evidence from the last passing run: Part B filled 20,190 and Part D nulled
    # 24,027, run after run, forever. That churn is why the NULL population
    # never drained and why every run spent its whole budget and still hit the
    # soft limit: the task was not slow, it was doing the same work repeatedly.
    #
    # This predicate is the SQL mirror of Part D's condition. Applying it to the
    # A/B write guards makes the pipeline a fixed point in the other direction:
    # those rows are left NULL by the part that would fill them, which is
    # exactly where Part D was going to leave them anyway. The terminal state of
    # every row is unchanged — only the pointless round trip is gone. It is NOT
    # a regrade and NOT a population change (Queue 300's gate); it changes when
    # a row settles, not what it settles to.
    _WOULD_CHURN = """
                          AND NOT (
                              {value} = nc.opening_probability
                              AND nc.opening_probability IS NOT NULL
                              AND (nc.opening_probability >= 0.95
                                   OR nc.opening_probability <= 0.05)
                              AND NOT EXISTS (
                                  SELECT 1 FROM futures_odds_snapshots fos_d
                                  WHERE fos_d.outcome_id = nc.outcome_id
                                  LIMIT 3 OFFSET 2
                              )
                          )
    """

    try:
        async with get_task_session() as session:
            stats["reset"] = 0

            # One-time remediation: NULL calibration_probability on golf and
            # hockey outcomes so Parts A/A2 recompute them. These sports had
            # inverted calibration curves in the 70-100% range because
            # commence_time inaccuracies caused mid-event prices to be used
            # as closing lines. The sanity check (Part A-sanity below) will
            # prevent the same problem from recurring.
            from datetime import date

            if date.today() <= date(2026, 6, 12):
                reset_gh = await session.execute(text("""
                        UPDATE futures_outcomes fo
                        SET calibration_probability = NULL
                        FROM futures_markets fm
                        WHERE fo.market_id = fm.id
                          AND fm.source = 'kalshi'
                          AND fm.status = 'resolved'
                          AND fm.llm_sport_category IN ('golf', 'hockey')
                          AND fo.calibration_probability IS NOT NULL
                    """))
                stats["reset_golf_hockey"] = reset_gh.rowcount
                if reset_gh.rowcount > 0:
                    await session.commit()
                    logger.info(
                        "Reset %d golf/hockey cal_probs for recomputation",
                        reset_gh.rowcount,
                    )
            else:
                stats["reset_golf_hockey"] = 0

            # Part A: Event-linked markets — real pre-event closing line
            # Batched at 100K. Pure SQL, no Python memory risk.
            # LATERAL subquery does one index seek per outcome via
            # idx_fos_outcome_captured(outcome_id, captured_at) instead
            # of DISTINCT ON which joins then sorts the full result set.
            # ORDER BY commence_time DESC so recent games are processed first.
            part_a_total = 0
            # Queue 300: a stable ASCENDING cursor over futures_outcomes.id
            # replaces the old `ORDER BY commence_time DESC ... LIMIT 20000` +
            # `if rowcount == 0: break`. Two things were wrong with that. The
            # window was re-selected from the head every batch, so any block of
            # rows that CANNOT be filled (a threshold outcome with no bid-backed
            # snapshot, or — after the churn guard below — an illiquid extreme
            # tail) sat permanently at the front of it; and because the loop
            # stopped the moment a batch filled nothing, one such block ended
            # the whole Part while older fillable rows were still waiting behind
            # it. The cursor moves past scanned-but-unfilled rows, so the old
            # tail is always reachable (gotcha #41) and the sweep terminates
            # when there is genuinely nothing left to look at rather than when
            # it stops being lucky.
            part_a_cursor = 0
            for _ in range(400):
                if _cal_remaining() <= 0:
                    stats["stopped_at"] = "part_a"
                    break
                if (_cal_time.monotonic() - _cal_start) > _PART_A_BUDGET_S:
                    stats["stopped_at"] = stats.get("stopped_at") or "part_a_share"
                    break
                # Queue #167 (#941/#1054) writer-side guard: for Kalshi
                # player-prop "<subject>: N+" OVER props, a settled no-bid snapshot
                # (yes_bid=0, yes_ask≈1.00) that lands before commence_time is a
                # degenerate post-settlement quote (gotcha #14), not a closing line
                # — e.g. "6+ total bases" at 0.96. Note the poison enters via
                # last_price: the poller uses last_price when yes_bid=0, and a
                # settled contract's last trade is ~0.99, so a last_price>0 gate
                # would NOT keep it out. The guard therefore requires a real resting
                # YES BID (fos.yes_bid > 0) — a genuine two-sided quote, matching the
                # read-side keep signature (current_yes_bid > 0). Threshold rows also
                # never fall back to the (also-degenerate) opening; if no bid-backed
                # snapshot exists, cal_prob stays NULL (correctly absent from the
                # curve) rather than a fabricated line. The `is_threshold` flag is
                # the SQL mirror of precompute_calibration.KALSHI_PROP_THRESHOLD_NAME_RE
                # (keep in sync); it is FALSE for every non-Kalshi/non-prop row so
                # this branch is a provable no-op for all other sources.
                _part_a_value = _part_a_value_sql(KALSHI_ARCHIVE_FORECAST_ENABLED)
                result_a = await _run_bounded(
                    session,
                    text(
                        _part_a_calibration_sql(
                            _WOULD_CHURN,
                            _part_a_value,
                            archive_forecast=KALSHI_ARCHIVE_FORECAST_ENABLED,
                        )
                    ),
                    {"cursor": part_a_cursor, "batch": _CAL_BATCH},
                    "part_a",
                )
                if result_a is None:
                    break
                row_a = result_a.mappings().first()
                await session.commit()
                scanned_a = int(row_a["scanned"] or 0)
                part_a_total += int(row_a["updated"] or 0)
                if scanned_a == 0:
                    break
                part_a_cursor = int(row_a["max_id"] or part_a_cursor)
                logger.info(
                    "Calibration Part A: scanned %d, filled %d (total %d, cursor %d)",
                    scanned_a,
                    int(row_a["updated"] or 0),
                    part_a_total,
                    part_a_cursor,
                )
            stats["with_commence"] = part_a_total
            stats["part_a_cursor"] = part_a_cursor

            # Part A-repair (Q436 / CAL-P117): re-select the closing line on rows
            # Parts A and C already wrote under the old, unclamped, unfiltered rule.
            #
            # This is the queue's ship. Every market in scope is long resolved, so
            # no future fill will ever revisit these rows — fixing the two writers
            # forward leaves ~24,000 published prices exactly as wrong as they are
            # today. Alex's 2026-08-28 ruling on `polymarket/baseball` is explicit
            # that they come back ("the rows return as good data ... the exclusion
            # empties itself"), and _REPAIR_SCOPE_SQL is that ruling's cell.
            #
            # The cursor lives in Redis, not in this function, for one reason: the
            # scan is a LATERAL seek per row over the whole cell, and a phase that
            # re-walks it every beat forever to find nothing would be a permanent
            # tax on a budget three other Parts are already competing for. It runs
            # until it drains, records DONE, and costs one GET a beat after that.
            # Restarting from 0 on a lost key is safe — the statement is a no-op on
            # rows it has already repaired (`IS DISTINCT FROM`), just not free.
            stats["repair_scanned"] = 0
            stats["repair_updated"] = 0
            stats["repair_state"] = "skipped"
            try:
                from app.tasks.redis_state import get_redis_client as _get_rc

                _repair_rc = _get_rc()
                _raw_cur = _repair_rc.get(_REPAIR_CURSOR_KEY)
                _cur_val = (
                    _raw_cur.decode() if isinstance(_raw_cur, bytes) else (_raw_cur or "")
                )
            except Exception as _rc_exc:  # noqa: BLE001 — Redis down must not stop the beat
                logger.warning("Part A-repair: cursor unavailable (%s), skipping", _rc_exc)
                _repair_rc = None
                _cur_val = _REPAIR_DONE

            if _repair_rc is not None and _cur_val != _REPAIR_DONE:
                stats["repair_state"] = "running"
                repair_cursor = int(_cur_val) if _cur_val.isdigit() else 0
                for _ in range(400):
                    # Same share discipline as Part A: leave the later Parts a
                    # slice. A repair that starves Part B is a new outage.
                    if _cal_remaining() <= _RESET_MIN_BUDGET_S:
                        stats["repair_state"] = "budget"
                        stats["stopped_at"] = stats.get("stopped_at") or "part_a_repair"
                        break
                    result_r = await _run_bounded(
                        session,
                        text(_part_a_repair_sql(_WOULD_CHURN)),
                        {"cursor": repair_cursor, "batch": _CAL_BATCH},
                        "part_a_repair",
                    )
                    if result_r is None:
                        stats["repair_state"] = "timeout"
                        break
                    row_r = result_r.mappings().first()
                    await session.commit()
                    scanned_r = int(row_r["scanned"] or 0)
                    stats["repair_scanned"] += scanned_r
                    stats["repair_updated"] += int(row_r["updated"] or 0)
                    if scanned_r == 0:
                        stats["repair_state"] = "done"
                        break
                    repair_cursor = int(row_r["max_id"] or repair_cursor)
                    logger.info(
                        "Calibration Part A-repair: scanned %d, repriced %d "
                        "(run total %d, cursor %d)",
                        scanned_r,
                        int(row_r["updated"] or 0),
                        stats["repair_updated"],
                        repair_cursor,
                    )
                try:
                    _repair_rc.set(
                        _REPAIR_CURSOR_KEY,
                        _REPAIR_DONE
                        if stats["repair_state"] == "done"
                        else str(repair_cursor),
                    )
                except Exception as _rc_exc:  # noqa: BLE001
                    # The work landed; only the bookmark did not. Next run rescans
                    # from the last durable cursor and no-ops over the repaired rows.
                    logger.warning("Part A-repair: cursor not persisted (%s)", _rc_exc)

            # Part A1-dg: DataGolf outcomes — opening_probability IS the calibration
            # price (model prediction, not a market price). No snapshot lookup needed.
            # #137 guard: never stamp a calibration price on a market whose
            # resolution_date is still in the future — that's a premature/glitch
            # resolution (gotcha #21, never guess). Requires the event to have
            # actually resolved (resolution_date <= now, falling back to
            # commence_time when resolution_date is missing).
            dg_result = await _run_bounded(
                session,
                text("""
                    UPDATE futures_outcomes fo
                    SET calibration_probability = fo.opening_probability
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.source = 'datagolf'
                      AND fm.status = 'resolved'
                      AND fo.calibration_probability IS NULL
                      AND fo.opening_probability IS NOT NULL
                      AND COALESCE(fm.resolution_date, fm.commence_time) <= NOW()
                """),
                {},
                "datagolf_direct",
            )
            if dg_result is not None:
                await session.commit()
                stats["datagolf_direct"] = dg_result.rowcount
            else:
                stats["datagolf_direct"] = 0

            # Part A2: Non-event markets with commence_time on the market itself.
            # Kalshi/DataGolf golf markets have event_id IS NULL but DO have
            # commence_time (adjusted by _fix_golf_commence_times). Part A
            # skips them because it JOINs events. Part B uses opening_captured_at
            # which grabs the first-ever price rather than the closing line.
            #
            # This part uses fm.commence_time to get the real pre-tournament
            # closing line — the last snapshot before the tournament starts.
            # Without this, calibration uses a stale price from when the market
            # first opened (potentially weeks before the tournament).
            #
            # Reset: null calibration_probability on outcomes that were previously
            # set by Part B (stale opening-day price) so Part A2 can recompute with
            # the proper closing line.
            #
            # #190 Item 2 — churn kill (was blowing the 600s soft limit on 2/4
            # slots). Without the EXISTS guard this UPDATE nulled ~237K rows EVERY
            # run, but only ~38% have a real pre-commence closing snapshot; the rest
            # fall back to opening_probability in Part A2 → cal == opening again →
            # re-nulled next run. That ~146K/run null→refill-with-opening→re-null
            # churn (plus its Part A2 LATERAL seeks) is what tripped
            # SoftTimeLimitExceeded, leaving the tile RED. The EXISTS clause nulls
            # ONLY rows Part A2 can genuinely improve (a valid snapshot strictly
            # before commence exists), so correctly-priced and price-less rows are
            # left alone and the reset becomes self-limiting / monotonic — the
            # remaining work drains and the task finishes inside 600s. Uses
            # idx_fos_outcome_captured(outcome_id, captured_at) for the seek.
            # #1100 monotonic + bounded reset. The #190 EXISTS(snapshot) guard did
            # not stop the churn: rows whose LAST pre-commence snapshot EQUALS
            # opening still passed EXISTS, so Part A2 refilled cal=opening and the
            # next run re-nulled them — a permanent null→opening→null loop that
            # (with its 194K-row A2 refill) blew the 600s soft limit. We now null
            # ONLY rows where the exact snapshot Part A2 will select (last
            # pre-commence, ORDER BY captured_at DESC LIMIT 1) differs from opening
            # via `<>` — which also correctly EXCLUDES rows with no pre-commence
            # snapshot (`NULL <> x` is NULL → filtered), preserving the old guard's
            # intent. So A2 genuinely moves every reset row off `cal = opening`, and
            # the reset set drains to 0 over a few cycles instead of churning
            # forever. Bounded chunks + a budget gate so the A2 refill immediately
            # after always has time to run inside the deadline (net-positive drain).
            reset_a2_total = 0
            for _ in range(200):
                if _cal_remaining() <= _RESET_MIN_BUDGET_S:
                    stats["stopped_at"] = stats["stopped_at"] or "reset_a2"
                    break
                reset_a2 = await _run_bounded(
                    session,
                    text("""
                        WITH targets AS (
                            SELECT fo.id
                            FROM futures_outcomes fo
                            JOIN futures_markets fm ON fm.id = fo.market_id
                            WHERE fm.status = 'resolved'
                              AND fm.event_id IS NULL
                              AND fm.commence_time IS NOT NULL
                              AND fm.source != 'datagolf'
                              AND fo.calibration_probability IS NOT NULL
                              AND fo.calibration_probability = fo.opening_probability
                              AND fo.opening_probability IS NOT NULL
                              AND (
                                  SELECT fos.probability
                                  FROM futures_odds_snapshots fos
                                  WHERE fos.outcome_id = fo.id
                                    AND fos.captured_at < fm.commence_time
                                    AND fos.probability > 0
                                    AND fos.probability < 1
                                  ORDER BY fos.captured_at DESC
                                  LIMIT 1
                              ) <> fo.opening_probability
                            LIMIT 20000
                        )
                        UPDATE futures_outcomes fo
                        SET calibration_probability = NULL
                        FROM targets t
                        WHERE fo.id = t.id
                    """),
                    {},
                    "reset_a2",
                    reserve_s=_RESET_MIN_BUDGET_S,
                )
                if reset_a2 is None:
                    break
                await session.commit()
                reset_a2_total += reset_a2.rowcount
                if reset_a2.rowcount == 0:
                    break
            stats["reset_a2"] = reset_a2_total
            if reset_a2_total > 0:
                logger.info("Calibration Part A2 reset: %d outcomes", reset_a2_total)

            # #4688 THE STUCK HEAD. This loop used to select the newest 20,000
            # NULL rows by `commence_time DESC` with no cursor, and break on
            # `rowcount == 0` — a window it re-selected identically every
            # iteration, because the UPDATE's own `COALESCE(...) IS NOT NULL`
            # guard discarded most of what the window handed it and those rows
            # stayed NULL. Measured on the 2026-09-10 20:10Z beat (terminal
            # `complete`, `stopped_at: None`, 82s of budget unspent — this was
            # never a starvation): the reset nulled 9,801 rows and this refill
            # re-priced 3,126. One unfillable head window permanently blocked
            # everything behind it, and the population behind it is not small —
            # 1,035,350 NULL rows in this scope, of which 969,290 have no
            # opening_probability at all and 912k of those have no pre-commence
            # snapshot either, so they can never be filled and were re-scanned
            # forever while the fillable tail was never reached.
            #
            # Two changes, and they are the idiom Part A-repair and Part B in
            # this same function already use:
            #
            # 1. The window carries the UPDATE's own fillability test, so every
            #    row selected is a row that will be written. That is what makes
            #    the `scanned == 0` break sound: it now means "no fillable rows
            #    remain past the cursor", where `rowcount == 0` meant "this one
            #    window happened to be unfillable" and stopped the whole part.
            # 2. A keyset cursor on `fo.id`. Not needed for correctness once (1)
            #    holds — filled rows leave the set on their own — but needed for
            #    COST: without it every batch re-scans from the top of a 1M-row
            #    population to find its 20,000, paying the EXISTS seek again each
            #    time. With it the whole run costs ONE pass over the id range.
            #
            # The fillability disjunct is exact, not a proxy: `opening IS NOT
            # NULL` alone would drop the 6.1% of opening-less rows (~57,000
            # measured) that a pre-commence snapshot can still price, which this
            # loop fills today. The EXISTS mirrors the LATERAL below it exactly;
            # if one moves the other must move with it.
            part_a2_total = 0
            part_a2_cursor = 0
            for _ in range(400):
                if _cal_remaining() <= 0:
                    stats["stopped_at"] = stats["stopped_at"] or "part_a2"
                    break
                result_a2 = await _run_bounded(session, text("""
                        WITH needs_cal AS (
                            SELECT fo.id AS outcome_id, fm.commence_time,
                                   fo.opening_probability
                            FROM futures_outcomes fo
                            JOIN futures_markets fm ON fm.id = fo.market_id
                            WHERE fm.status = 'resolved'
                              AND fo.calibration_probability IS NULL
                              AND fm.commence_time IS NOT NULL
                              AND (fm.event_id IS NULL)
                              AND fo.id > :cursor
                              AND (
                                  fo.opening_probability IS NOT NULL
                                  OR EXISTS (
                                      SELECT 1
                                      FROM futures_odds_snapshots fos
                                      WHERE fos.outcome_id = fo.id
                                        AND fos.captured_at < fm.commence_time
                                        AND fos.probability > 0
                                        AND fos.probability < 1
                                  )
                              )
                            ORDER BY fo.id
                            LIMIT :batch
                        ), upd AS (
                            UPDATE futures_outcomes fo
                            SET calibration_probability = COALESCE(
                                closing.probability, nc.opening_probability
                            )
                            FROM needs_cal nc
                            LEFT JOIN LATERAL (
                                SELECT fos.probability
                                FROM futures_odds_snapshots fos
                                WHERE fos.outcome_id = nc.outcome_id
                                  AND fos.captured_at < nc.commence_time
                                  AND fos.probability > 0 AND fos.probability < 1
                                ORDER BY fos.captured_at DESC
                                LIMIT 1
                            ) closing ON true
                            WHERE fo.id = nc.outcome_id
                              AND COALESCE(closing.probability, nc.opening_probability) IS NOT NULL
                            RETURNING fo.id
                        )
                        SELECT (SELECT COUNT(*) FROM upd) AS updated,
                               (SELECT COUNT(*) FROM needs_cal) AS scanned,
                               (SELECT MAX(outcome_id) FROM needs_cal) AS max_id
                    """), {"cursor": part_a2_cursor, "batch": _CAL_BATCH}, "part_a2")
                if result_a2 is None:
                    break
                row_a2 = result_a2.mappings().first()
                await session.commit()
                scanned_a2 = int(row_a2["scanned"] or 0)
                part_a2_total += int(row_a2["updated"] or 0)
                if scanned_a2 == 0:
                    break
                part_a2_cursor = int(row_a2["max_id"] or part_a2_cursor)
                logger.info(
                    "Calibration Part A2: scanned %d, priced %d (total %d, cursor %d)",
                    scanned_a2,
                    int(row_a2["updated"] or 0),
                    part_a2_total,
                    part_a2_cursor,
                )
            stats["with_market_commence"] = part_a2_total
            stats["part_a2_cursor"] = part_a2_cursor

            # Part A-sanity: Revert calibration_probability to opening_probability
            # when the computed value diverges too far from opening, indicating
            # that commence_time was wrong and the "closing line" was actually an
            # in-play price. This primarily affects:
            #   - Golf: commence_time heuristic (close_time - 4.5 days) can be
            #     inaccurate when DataGolf schedule isn't available, grabbing
            #     mid-tournament prices
            #   - Hockey: unlinked markets with ticker-derived commence_time that
            # No arbitrary sanity check — if calibration is off, we need to
            # find and fix the specific miscalculation (wrong commence_time,
            # wrong snapshot selection, etc.), not paper over it with filters.
            stats["sanity_reverted"] = 0

            # Part B: Non-event markets WITHOUT commence_time — settled price
            # or opening fallback. These are non-golf futures (elections,
            # economics, etc.) that have no tournament start date.
            # Batched at 100K. LATERAL subquery for efficient index seeks.
            part_b_total = 0
            # Queue 300: this is where the churn lived. The old window was
            # `LIMIT 20000` with NO ORDER BY at all — an unstable window that in
            # practice returned the same physical rows every batch, and those
            # rows were the ~24k illiquid extreme tails Part D had nulled at the
            # end of the previous run. Part B refilled them from opening, Part D
            # nulled them again, and the genuinely unpriced tail behind them was
            # never reached. Stable ascending id + the Part-D churn guard breaks
            # the loop from both ends.
            part_b_cursor = 0
            _part_b_value = "COALESCE(settled.probability, nc.opening_probability)"
            for _ in range(400):
                if _cal_remaining() <= 0:
                    stats["stopped_at"] = stats["stopped_at"] or "part_b"
                    break
                result_b = await _run_bounded(session, text(f"""
                        WITH needs_cal AS (
                            SELECT fo.id AS outcome_id, fo.opening_captured_at,
                                   fo.opening_probability
                            FROM futures_outcomes fo
                            JOIN futures_markets fm ON fm.id = fo.market_id
                            LEFT JOIN events e ON e.id = fm.event_id
                            WHERE fm.status = 'resolved'
                              AND fo.calibration_probability IS NULL
                              AND (fm.event_id IS NULL OR e.commence_time IS NULL)
                              -- #4688 D1: this Part is documented as the one for
                              -- non-event markets WITHOUT a commence_time, but
                              -- that half of the contract was never in the SQL.
                              -- The disjunct above tests the EVENT's boundary
                              -- (`e.commence_time`); every Part A2 market has
                              -- `fm.event_id IS NULL`, so the first arm fires and
                              -- Part B admitted A2's entire population whatever
                              -- the MARKET's own commence_time said. It then
                              -- priced those rows off `opening_captured_at + 1h`
                              -- — the opening-day price — which is the exact
                              -- symptom #4688 is named for: A2 nulls a row so it
                              -- can be repriced to its real pre-commence closing
                              -- line, A2's refill does not reach it, Part B
                              -- stamps the opening back on, and the next beat
                              -- nulls it again. A closed loop, ~6,700 rows a run.
                              -- The stuck-head fix above is what drains A2's own
                              -- rows; this is what stops the loop re-forming if
                              -- A2 is ever cut short by budget mid-sweep, which
                              -- is the one case where Part B could still see them.
                              -- Excludes EXACTLY A2's refill scope and nothing
                              -- else: event-linked rows are untouched, and the
                              -- unpriceable remainder (no opening, no snapshot)
                              -- was already dropped by this Part's own
                              -- `IS NOT NULL` write guard, so no row loses a
                              -- price it was getting.
                              AND NOT (
                                  fm.event_id IS NULL
                                  AND fm.commence_time IS NOT NULL
                              )
                              AND fo.id > :cursor
                            ORDER BY fo.id
                            LIMIT :batch
                        ), upd AS (
                            UPDATE futures_outcomes fo
                            SET calibration_probability = {_part_b_value}
                            FROM needs_cal nc
                            LEFT JOIN LATERAL (
                                SELECT fos.probability
                                FROM futures_odds_snapshots fos
                                WHERE fos.outcome_id = nc.outcome_id
                                  AND nc.opening_captured_at IS NOT NULL
                                  AND fos.captured_at >= nc.opening_captured_at + INTERVAL '1 hour'
                                  AND fos.probability > 0 AND fos.probability < 1
                                ORDER BY fos.captured_at ASC
                                LIMIT 1
                            ) settled ON true
                            WHERE fo.id = nc.outcome_id
                              AND {_part_b_value} IS NOT NULL
                              {_WOULD_CHURN.format(value=_part_b_value)}
                            RETURNING fo.id
                        )
                        SELECT (SELECT COUNT(*) FROM upd) AS updated,
                               (SELECT COUNT(*) FROM needs_cal) AS scanned,
                               (SELECT MAX(outcome_id) FROM needs_cal) AS max_id
                    """), {"cursor": part_b_cursor, "batch": _CAL_BATCH}, "part_b")
                if result_b is None:
                    break
                row_b = result_b.mappings().first()
                await session.commit()
                scanned_b = int(row_b["scanned"] or 0)
                part_b_total += int(row_b["updated"] or 0)
                if scanned_b == 0:
                    break
                part_b_cursor = int(row_b["max_id"] or part_b_cursor)
                logger.info(
                    "Calibration Part B: scanned %d, filled %d (total %d, cursor %d)",
                    scanned_b,
                    int(row_b["updated"] or 0),
                    part_b_total,
                    part_b_cursor,
                )
            stats["without_commence"] = part_b_total
            stats["part_b_cursor"] = part_b_cursor

            # Part C: Rescue EVENT-LINKED outcomes where Part A fell back to
            # opening_probability (no pre-event snapshots existed).
            # Uses the last non-extreme snapshot BEFORE event start.
            # Restricted to event-linked markets only — for non-event markets,
            # opening_probability is the correct calibration price.
            rescued_total = 0
            for _ in range(100):
                if _cal_remaining() <= 0:
                    stats["stopped_at"] = stats["stopped_at"] or "part_c"
                    break
                result_c = await _run_bounded(
                    session,
                    text(_part_c_calibration_sql()),
                    {},
                    "part_c",
                )
                if result_c is None:
                    break
                await session.commit()
                if result_c.rowcount == 0:
                    break
                rescued_total += result_c.rowcount
            stats["rescued"] = rescued_total

            await session.commit()

            # Part D: Null calibration_probability for extreme untradeable tails.
            # Outcomes with ≤2 snapshots at extreme prices (≥0.95 or ≤0.05)
            # where calibration fell back to opening are illiquid threshold
            # tails (e.g. "Player: 3+ Goals" at 0.99 with 1 snapshot).
            #
            # Queue 300: this was the one unbounded statement left in the run —
            # no deadline check, no statement timeout — so an already-spent
            # budget could still be pushed past the 600s soft limit here. It is
            # idempotent cleanup that runs every beat, so skipping it on an
            # exhausted budget costs one cycle and protects the whole run.
            stats["illiquid_tails_nulled"] = 0
            if _cal_remaining() <= 0:
                stats["stopped_at"] = stats.get("stopped_at") or "part_d"
                illiquid_result = None
            else:
                illiquid_result = await _run_bounded(session, text("""
                    UPDATE futures_outcomes fo
                    SET calibration_probability = NULL
                    FROM futures_markets fm
                    WHERE fo.market_id = fm.id
                      AND fm.status = 'resolved'
                      AND fo.calibration_probability IS NOT NULL
                      AND fo.opening_probability IS NOT NULL
                      AND (fo.opening_probability >= 0.95 OR fo.opening_probability <= 0.05)
                      AND fo.calibration_probability = fo.opening_probability
                      AND NOT EXISTS (
                          SELECT 1 FROM futures_odds_snapshots fos
                          WHERE fos.outcome_id = fo.id
                          LIMIT 3 OFFSET 2
                      )
                """), {}, "part_d")
            if illiquid_result is not None:
                stats["illiquid_tails_nulled"] = illiquid_result.rowcount
                if illiquid_result.rowcount > 0:
                    await session.commit()
                    logger.info(
                        "Part D: nulled %d untradeable outcomes from calibration",
                        illiquid_result.rowcount,
                    )

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Compute calibration prices error: %s", e)

    stats["elapsed_s"] = round(_cal_time.monotonic() - _cal_start, 1)
    # Queue 300: say which of the three things happened, rather than leaving the
    # caller to infer it from a `stopped_at` that used to stay None even on a
    # run that overran its own deadline by a minute.
    from app.utils.task_resumability import terminal_state as _terminal_state

    stats["terminal"] = _terminal_state(
        exhausted=stats.get("stopped_at") is None,
        failed_chunks=(),
        interrupted=stats.get("stopped_at") is not None,
        error=bool(stats["errors"]),
    )
    logger.info(
        "Calibration prices: reset=%d, reset_golf_hockey=%d, reset_a2=%d, "
        "event_linked=%d, non_event=%d, rescued=%d, sanity_reverted=%d, "
        "illiquid=%d, repair=%s(scanned=%d repriced=%d), "
        "errors=%d, stopped_at=%s, elapsed=%.1fs",
        stats["reset"],
        stats.get("reset_golf_hockey", 0),
        stats.get("reset_a2", 0),
        stats["with_commence"],
        stats["without_commence"],
        stats["rescued"],
        stats.get("sanity_reverted", 0),
        stats.get("illiquid_tails_nulled", 0),
        stats.get("repair_state", "skipped"),
        stats.get("repair_scanned", 0),
        stats.get("repair_updated", 0),
        len(stats["errors"]),
        stats.get("stopped_at"),
        stats["elapsed_s"],
    )
    return stats


async def _backfill_closing_lines():
    """Pre-compute closing line probabilities on completed events.

    For each completed event that has odds_snapshots before commence_time,
    finds the last snapshot and stores it as closing_home/away_probability.
    Runs in batches to stay within Celery time limits.
    """
    stats = {"updated": 0, "closing_spreads": 0, "closing_totals": 0, "errors": []}

    try:
        async with get_task_session() as session:
            # Only process events that don't already have closing_home_probability
            # and have both commence_time and scores. Process in batches of 5000.
            result = await session.execute(text("""
                    WITH events_needing_closing AS (
                        SELECT e.id, e.commence_time
                        FROM events e
                        WHERE e.status IN ('completed', 'closed')
                          AND e.closing_home_probability IS NULL
                          AND e.commence_time IS NOT NULL
                          AND e.home_score IS NOT NULL
                          AND e.away_score IS NOT NULL
                        LIMIT 5000
                    )
                    UPDATE events e
                    SET closing_home_probability = cl.home_win_probability,
                        closing_away_probability = 1.0 - cl.home_win_probability
                    FROM events_needing_closing enc
                    LEFT JOIN LATERAL (
                        SELECT os.home_win_probability
                        FROM odds_snapshots os
                        WHERE os.event_id = enc.id
                          AND os.captured_at < enc.commence_time
                          AND os.home_win_probability IS NOT NULL
                          AND os.home_win_probability > 0
                          AND os.home_win_probability < 1
                        ORDER BY os.captured_at DESC
                        LIMIT 1
                    ) cl ON true
                    WHERE e.id = enc.id
                      AND cl.home_win_probability IS NOT NULL
                """))
            stats["updated"] = result.rowcount
            await session.commit()

            # Backfill closing spreads — last snapshot before commence_time
            # with a non-null home_spread.
            spread_result = await session.execute(text("""
                    WITH events_needing_spread AS (
                        SELECT e.id, e.commence_time
                        FROM events e
                        WHERE e.status IN ('completed', 'closed')
                          AND e.closing_home_spread IS NULL
                          AND e.commence_time IS NOT NULL
                          AND e.home_score IS NOT NULL
                        LIMIT 5000
                    )
                    UPDATE events e
                    SET closing_home_spread = cs.home_spread,
                        closing_home_spread_odds = cs.home_spread_odds,
                        closing_away_spread_odds = cs.away_spread_odds
                    FROM events_needing_spread ens
                    LEFT JOIN LATERAL (
                        SELECT os.home_spread, os.home_spread_odds,
                               os.away_spread_odds
                        FROM odds_snapshots os
                        WHERE os.event_id = ens.id
                          AND os.captured_at < ens.commence_time
                          AND os.home_spread IS NOT NULL
                        ORDER BY os.captured_at DESC
                        LIMIT 1
                    ) cs ON true
                    WHERE e.id = ens.id
                      AND cs.home_spread IS NOT NULL
                """))
            stats["closing_spreads"] = spread_result.rowcount
            await session.commit()

            # Backfill closing totals — last snapshot before commence_time
            # with a non-null over_under.
            totals_result = await session.execute(text("""
                    WITH events_needing_totals AS (
                        SELECT e.id, e.commence_time
                        FROM events e
                        WHERE e.status IN ('completed', 'closed')
                          AND e.closing_over_under IS NULL
                          AND e.commence_time IS NOT NULL
                          AND e.home_score IS NOT NULL
                        LIMIT 5000
                    )
                    UPDATE events e
                    SET closing_over_under = ct.over_under,
                        closing_over_odds = ct.over_odds,
                        closing_under_odds = ct.under_odds
                    FROM events_needing_totals ent
                    LEFT JOIN LATERAL (
                        SELECT os.over_under, os.over_odds, os.under_odds
                        FROM odds_snapshots os
                        WHERE os.event_id = ent.id
                          AND os.captured_at < ent.commence_time
                          AND os.over_under IS NOT NULL
                        ORDER BY os.captured_at DESC
                        LIMIT 1
                    ) ct ON true
                    WHERE e.id = ent.id
                      AND ct.over_under IS NOT NULL
                """))
            stats["closing_totals"] = totals_result.rowcount
            await session.commit()

    except Exception as e:
        stats["errors"].append(str(e))
        logger.error("Closing line backfill error: %s", e)

    logger.info(
        "Closing line backfill: %d probabilities, %d spreads, %d totals updated, %d errors",
        stats["updated"],
        stats["closing_spreads"],
        stats["closing_totals"],
        len(stats["errors"]),
    )
    return stats
