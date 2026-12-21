"""Kalshi WebSocket consumer task.

Long-running process that streams live prices and settlement events from
Kalshi's WebSocket API. Replaces the 2-minute REST polling for linked markets
with sub-second latency updates.

Channels:
  - ticker: price updates → batch-write FuturesOutcome.current_probability
  - market_lifecycle_v2: settlement → mark FuturesMarket as resolved
"""

import asyncio
import contextlib
import contextvars
import functools
import logging
import math
import os
import time
from collections.abc import Collection, Iterator, Mapping
from datetime import datetime, timezone

from app.utils.kalshi_market_status import is_terminal
from app.tasks.ws_consumer_sessions import owns_consumer_sessions  # #2471
from app.utils.market_quote_push import queue_market_change
from app.utils.market_settlement import settled_values
from app.utils.heap_trim import release_free_heap  # #11218
from app.utils.repair_lock_budget import (
    SET_LOCK_TIMEOUT_SQL,
    is_lock_timeout,
    lock_timeout_value,
)

logger = logging.getLogger(__name__)


#: Q460 / #10090 — reread the full eligible subscription scope every thirty
#: minutes. An unchanged scope keeps its healthy sockets and buffered inputs;
#: changed mappings/policy still use the existing drain/rebuild path. #10090
#: 11/01: was ten. Each Polymarket re-read is a 25-110 s catalog read whose
#: install fences flushes (06:32Z: fence 1.98 s, a 529 ms headline wait); a
#: game turning live is admitted at once by the admission watchers, not by
#: this timer, so only new non-live markets wait longer for their socket.
SUBSCRIPTION_REFRESH_SECONDS = int(
    os.getenv("WS_SUBSCRIPTION_REFRESH_SECONDS", "1800")
)

#: Q491 — the interval between flush STARTS (#10090: start to start, so a
#: flush's own work is not added to it; `run_flush_cadence`). Both sockets share
#: it, as they share the recycle timer above, so the two cannot drift to
#: different write cadences on the same dyno. Named rather than inlined because
#: it is also the RETRY interval: a flush that fails re-queues its batch, and
#: this is how long after the failure the price waits for the next attempt.
PRICE_FLUSH_SECONDS = float(os.getenv("WS_PRICE_FLUSH_SECONDS", "2"))

# #10737: leave one of the task engine's existing 3+2 slots outside this
# grade class. Other consumer operations can still contend for that slot.
OPEN_CONTRACT_GRADE_CONCURRENCY = 4

# Q491 repair (CERT-654 BLOCK). The periodic flush can afford to requeue a failed
# batch because another flush is `PRICE_FLUSH_SECONDS` away. **The final flush has
# no successor** — after it the consumer returns and the buffer is garbage — so
# requeueing there discarded the batch exactly as the pre-Q491 code did, and the
# recycle path runs it every `SUBSCRIPTION_REFRESH_SECONDS`, not just at shutdown.
# The last drain therefore RETRIES instead of requeueing.
#
# No sleep between attempts, deliberately: this runs inside a `finally` that is
# also reached via `CancelledError`, and awaiting a sleep during cancellation
# raises immediately and would abandon the drain. Each attempt opens a FRESH
# session (and so a fresh connection), which is what a connection-level transient
# actually needs in order to clear.
FINAL_FLUSH_ATTEMPTS = int(os.getenv("WS_FINAL_FLUSH_ATTEMPTS", "3"))

#: #10661 — how long one periodic flush phase may WAIT for any single row lock.
#: A sibling writer holding a game's rows used to stall every later game in the
#: flush; past this the phase rolls back with SQLSTATE 55P03, keeps its prices
#: buffered for the next flush, and the independent phases after it proceed.
#: Transaction-local (`SET_LOCK_TIMEOUT_SQL`), so a pooled connection never
#: carries it. It bounds each lock acquisition, not the phase or pool checkout.
#: The final drain does NOT use it: `FINAL_FLUSH_ATTEMPTS` back-to-back attempts
#: would otherwise give up on a lock held ~1.5 s and drop the last prices.
#:
#: #10090 — 50 ms, not 500, now that a held phase's quotes reach the stamp
#: through `HeldRowQuotes` (#11138's overlay) the moment the write gives up:
#: the budget only decides how long a received quote waits before that. Root's
#: real-PG lab (attempt21, a foreign holder on the Kalshi home row ~3.35 s):
#: Kalshi .375 reached headline and chart in 5087.73 ms on the parent, 568.84 ms
#: held at 500 ms, 105.22 ms held at 50 ms. Not lower: at 1 ms (attempt23) a 20 ms
#: lock that a newer stored row made ambiguous rendered in 2044 ms against 44 ms.
PRICE_PHASE_LOCK_TIMEOUT_MS = 50

#: #14651 — ask-ceiling writes yield quickly so they never stall or lock out the
#: stream's primary price writes (`PRICE_PHASE_LOCK_TIMEOUT_MS`).
ASK_CEILING_LOCK_TIMEOUT_MS = 10

#: #10090 — the first lock attempt of a live phase in a periodic flush that
#: has the held overlay. A refusal costs no 50 ms wait for the phases after
#: it; the same phase then gets its ordinary `PRICE_PHASE_LOCK_TIMEOUT_MS`
#: attempt in this flush (overlay refused as ambiguous) or at the next flush
#: start (overlay admitted or unknown), never a second short probe. Legs the
#: overlay cannot carry (a settled market, a leg buffered without its mark)
#: also wait for that next start. The beside pass never probes: it writes at
#: the ordinary budget at once, because its own clock is not the main flush's
#: cadence and a probe refusal there would wait past the next main start.
SHORT_PROBE_LOCK_TIMEOUT_MS = 1

#: #10090 — how long one periodic flush may keep STARTING phases that hold no
#: live game. Production 2026-10-08 00:25–00:35Z (run b47fefde): a flush on the
#: 2 s cadence took 1.5–3.3 min, because it wrote every game that ticked since
#: the last one — ~55 s of per-game phases across ~976 subscribed events — and
#: then one ~1,300-row futures/props transaction, so a live game's moving price
#: waited minutes for its turn. Live games are now planned first and always
#: written (`linked_first_phases`); past this budget the remaining phases stay
#: buffered, at the front, for the next flush. Never applied to the final drain.
FLUSH_BUDGET_SECONDS = 2 * PRICE_FLUSH_SECONDS

#: #10090 — opt-in Kalshi cadence, the #10662 Polymarket shape. Unset, the
#: consumer keeps the shared 2 s timer and the refresher's 2 s per-event floor,
#: which together cap a held game at one Kalshi stamp per 2 s (production
#: 2026-10-08 17:05–17:12Z: 20–28 flushes a minute, most ~1 s of work then idle
#: until the next 2 s start). Set, it is the timer and the blend floor. The
#: failed-write retry keeps `PRICE_FLUSH_SECONDS` and the non-live budget keeps
#: `FLUSH_BUDGET_SECONDS`: the budget counts live-phase time too, so halving it
#: would starve non-live phases whenever live work takes 2-4 s.
KALSHI_FLUSH_PERIOD_ENV = "KALSHI_WS_PRICE_FLUSH_SECONDS"


def kalshi_flush_cadence():
    """``(period, blend_floor, failed_retry, budget)`` for one consumer run.

    ``failed_retry`` is ``None`` without the override, so the unset path calls
    the cadence exactly as before; ``budget`` is always ``None`` (the module
    `FLUSH_BUDGET_SECONDS`, read at call time). Raises
    ValueError for anything but a positive finite number.
    """
    import math

    from app.tasks.live_blend_refresh import DEFAULT_MIN_REFRESH_INTERVAL_S

    override = os.getenv(KALSHI_FLUSH_PERIOD_ENV)
    if override is None:
        return PRICE_FLUSH_SECONDS, DEFAULT_MIN_REFRESH_INTERVAL_S, None, None
    try:
        period = float(override)
    except ValueError as invalid:
        raise ValueError(
            f"{KALSHI_FLUSH_PERIOD_ENV} must be a positive finite number"
        ) from invalid
    if not math.isfinite(period) or period <= 0:
        raise ValueError(f"{KALSHI_FLUSH_PERIOD_ENV} must be a positive finite number")
    return period, period, PRICE_FLUSH_SECONDS, None

#: #10090 — the most rows one non-live phase packs. Pre-game games are packed
#: whole, several per transaction, and futures/props whole MARKETS at a time, so
#: the budget can stop between phases instead of behind one unbounded one. A
#: single game or market larger than this is still one phase, never cut.
NONLIVE_PHASE_MAX_ROWS = 200

#: #10090 — the most games one non-live phase packs. The phase's blend refresh
#: stamps each of its games, so its cost grows per game, and the longest phase
#: a flush starts before its budget runs out is what the next flush's live games
#: wait behind. Production's ~0.5 s per game phase puts eight at a few seconds.
NONLIVE_PHASE_MAX_GAMES = 8


def flush_budget_spent(
    flush_started, phase, event_id_by_outcome, live_events, budget_seconds=None,
):
    """#10090 — True when a periodic flush should leave ``phase`` buffered.

    Never for a phase holding a live game's outcome, never without a start
    (the final drain, a direct call) and never without a live set (the
    pre-#10090 plan). Read on the refresher's clock, which `flush_started` is.
    ``budget_seconds`` is the run's (`kalshi_flush_cadence`); ``None`` reads
    `FLUSH_BUDGET_SECONDS` at call time.
    """
    if flush_started is None or live_events is None:
        return False
    if any(event_id_by_outcome.get(oid) in live_events for oid in phase):
        return False
    from app.tasks.live_blend_refresh import _mono

    budget = FLUSH_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    return _mono() - flush_started >= budget


def kalshi_non_speaking_ticker(external_id: str | None) -> bool:
    """Suppress blend triggers only for a known series rejected by admission.

    Classify the MARKET ticker, just like LiveBlendRefresher._read_groups.
    Missing/empty/unknown series retain refresh rather than guess at new rules.
    """
    from app.utils.prediction_market_matching import feeds_win_prob_blend
    from app.utils.sport_keys import (
        KALSHI_FUTURES_TICKER_TO_SPORT_KEY,
        KALSHI_TICKER_TO_SPORT_KEY,
    )

    if not isinstance(external_id, str) or not external_id:
        return False
    prefix, separator, suffix = external_id.lower().partition("-")
    if not separator or not suffix or feeds_win_prob_blend(external_id):
        return False
    return (
        prefix in KALSHI_TICKER_TO_SPORT_KEY
        or prefix in KALSHI_FUTURES_TICKER_TO_SPORT_KEY
    )


def kalshi_headline_aux_ticker(external_id: str | None) -> bool:
    """#10090 (Argon flush-loop Rank 3) — True when the refresher's Kalshi read
    (`LiveBlendRefresher._read_groups`) leaves this market's outcomes out of
    the headline: a ticker that does not feed the blend. A missing or empty
    ticker IS read there (the resolver's name fallback), so it is not.

    Wider than `kalshi_non_speaking_ticker`, which keeps unknown series in
    their event's cohort rather than guess. It never decides cohort membership
    (the outcomes stay in `_KalshiHeadlineEvents`, so their phase priority and
    the owner's in-flight fence are unchanged). For a LIVE game it decides
    phase ORDER (`linked_first_phases`) and, since A1, STAMPING: a board
    commit queues no stamp, stages no receipt mark and fences no beside stamp;
    the game is stamped when its headline phase commits. A non-live game and
    the final drain keep the whole cohort.

    That is safe only while this rule is the exact inverse of the refresher's
    Kalshi read; a read term added without the matching `feeds_win_prob_blend`
    rule leaves a read row unstamped. The whole read is pinned offline
    (`test_r2_the_refreshers_kalshi_read_has_exactly_the_four_terms_the_aux_rule_inverts`).
    """
    from app.utils.prediction_market_matching import feeds_win_prob_blend

    return (
        isinstance(external_id, str) and bool(external_id)
        and not feeds_win_prob_blend(external_id)
    )


class _KalshiHeadlineEvents(Mapping[int, int]):
    """Live view of existing event admission, omitting known non-speakers.

    Unknown identities retain their full event cohort. Admission may bridge an
    outcome while a flush awaits publication; read the owner maps in place so
    the existing unfinished-event fences see that bridge immediately.
    """

    def __init__(self, events: Mapping[int, int], non_speakers: Collection[int]):
        self.events = events
        self.non_speakers = non_speakers

    def __getitem__(self, outcome_id: int) -> int:
        if outcome_id in self.non_speakers:
            raise KeyError(outcome_id)
        return self.events[outcome_id]

    # #10090 — the same answers as `Mapping.get` / `in`, without raising and
    # catching a KeyError per miss. The flush reads this view per buffered
    # outcome, several times per phase, and most of the buffer is open
    # contracts with no event (production 2026-10-29: tens of thousands
    # buffered), so the exception path was most of the flush's CPU.
    def get(self, outcome_id, default=None):
        if outcome_id in self.non_speakers:
            return default
        return self.events.get(outcome_id, default)

    def __contains__(self, outcome_id) -> bool:
        return outcome_id not in self.non_speakers and outcome_id in self.events

    def events_of(self, outcome_ids) -> set[int]:
        """`event_ids_for_outcomes(self, outcome_ids)`, the same set. A flush's
        unfinished outcomes are the whole buffer, many times the admitted
        outcomes, so a set larger than the owner map is matched from the map."""
        if isinstance(outcome_ids, (set, frozenset)) and len(outcome_ids) > len(self.events):
            return {
                event for oid, event in self.events.items()
                if event is not None and oid in outcome_ids
                and oid not in self.non_speakers
            }
        return {event for event in map(self.get, outcome_ids) if event is not None}

    def __iter__(self) -> Iterator[int]:
        return (oid for oid in self.events if oid not in self.non_speakers)

    def __len__(self) -> int:
        return sum(1 for _ in self)


#: #10090 — True inside a flush's `serve_live_beside` task. Its awaits run
#: beside that flush's own phase transaction, so `_KalshiPriceOwner` keeps
#: them out of the flush's sequential waits (`_FlushTimings.waited`).
_WRITING_BESIDE = contextvars.ContextVar("kalshi_writing_beside", default=False)


def live_input_waiting(buffer, batch, event_id_by_outcome, live_events):
    """#10090 — True when ``buffer`` holds input for a live game that
    ``batch`` (this flush's snapshot) does not: a new outcome, or a value that
    changed since the snapshot. An entry still equal to its snapshot (a phase
    this flush has not reached, or one a lock timeout kept) is not new input.
    """
    if not live_events:
        return False
    return any(
        entry != batch.get(oid) and event_id_by_outcome.get(oid) in live_events
        for oid, entry in buffer.items()
    )


def yield_written_nonlive_tail(
    buffer, phase, written_outcome_ids, event_id_by_outcome, live_events,
    final_drain,
):
    """A served nonlive cohort's newer quotes yield to untouched tail work.

    Called under the buffer lock after commit and ordinary removal. Never
    moves live quotes, failed/unwritten rows, or final-drain work. The retained
    entry is still the newest one; only its scheduling position changes.
    """
    if final_drain or not live_events or any(
        event_id_by_outcome.get(oid) in live_events for oid in phase
    ):
        return
    written = set(written_outcome_ids)
    for oid, entry in phase.items():
        if oid in written and oid in buffer and buffer[oid] != entry:
            newest = buffer.pop(oid)
            buffer[oid] = newest


def live_preempts_tail(
    flush_started, period, nonlive_started, buffer, batch, event_id_by_outcome,
    live_events,
):
    """#10090 — True when a periodic flush should stop before a non-live phase
    because a live game has new input waiting (see `flush_prices`).

    Only after ``period`` on the refresher's clock and once at least one
    non-live phase has started (``nonlive_started``), so preemption permits
    nonlive work before yielding. Never without a start (the final drain, a direct
    call) or without a live set.
    """
    if flush_started is None or not live_events or not nonlive_started:
        return False
    from app.tasks.live_blend_refresh import _mono

    if _mono() - flush_started < period:
        return False
    return live_input_waiting(buffer, batch, event_id_by_outcome, live_events)


class _FlushTimings:
    """#10090 — where the Kalshi flush time went, per stats-line minute.

    `save` is the price pipeline (rows written, including their lock waits),
    `publish` the market invalidations, `stamp` the event blend refresh, and
    `rank_commit` the rest of the flush: re-rank, commit, session checkout and
    bookkeeping. One flush's phases are the transactions it opened.

    A flush's bucket time is held IN FLIGHT and joins the minute only with
    that flush's total (`flushed`), so a stats-line reset mid-flush cannot
    split the two and misattribute `rank_commit` (CERT-4016 follow-up).

    Pipelined stamps (#10090): `stamp` overlaps the next phase's write, so the
    buckets can sum past `total` and `rank_commit`, the floored remainder,
    reads low. `total` below `save + publish + stamp` is that overlap.

    Beside (#10090): a live phase written while the flush waits on a non-live
    transaction adds its `save` and its phase here, overlapping that flush's
    own, and none of its awaits to `slowest` (`flush_prices` ``beside``).

    Cross-flush (#10090): a refresh may outlive the flush that started it. Its
    time joins whichever flush returns after it ends, so `stamp` is the
    minute's refresh time, not any one flush's own: never read it, or
    `rank_commit`, as a per-flush or per-origin stage time.

    WHERE THE LONGEST FLUSH WAITED (#10090): `slowest` is the minute's longest
    flush's own awaits, timed on that flush's clock around its own calls
    (`waited`): `db` from opening a phase's session to its commit returning
    (checkout, lock waits, writes, re-rank and commit, indistinguishable here),
    `publish` its market invalidation call, `stamp_wait` its waits on the
    blend refresh (a join, or the final drain's inline refresh of an empty
    batch; a periodic empty batch starts owed stamps on a task). They are
    sequential awaits of one coroutine, so they never overlap and never exceed
    `max`; the rest is unattributed, not a stage. The refresh's own work on
    its task is not here. `db_phase` is that flush's slowest phase: its time,
    live or nonlive, and rows.

    INSIDE `db` (#10090): `slowest_db` splits that same flush's `db` into
    spans NESTED in it, so they are part of `db`, never added to it:
    `set_lock` the phase's first execute (the lock-timeout SET; an
    AsyncSession checks its connection out lazily, so pool checkout and
    connection setup land here), `save` the price pipeline (the `save` bucket's
    own time, the row writes and their lock waits), `rerank` the field
    re-rank execute. `unknown` is `db` minus those three: session enter, the
    buffer re-read, exit and commit, and anything else. It is not commit. A
    final drain sets no lock timeout, so its checkout lands in `save`.

    INSIDE `set_lock` (#10090): its bracket splits the same span by the
    consumer engine's own pool events (`ws_consumer_sessions.checkout_probe`):
    `checkout` until the pool handed the connection over (queue wait, any
    connect, the pre-ping), `set` the rest (BEGIN and the SET). `full_at_start`
    is K of the flush's P set_lock spans that began with every pool slot out;
    `connects` and `connect` are the connects inside them, part of `checkout`.
    """

    BUCKETS = ("save", "publish", "stamp")
    WAITS = ("db", "publish", "stamp_wait")
    WITHIN_DB = ("set_lock", "save", "rerank")
    LOCK_SPLIT = ("checkout", "full", "spans", "connects", "connect", "set")

    def __init__(self):
        self.in_flight = dict.fromkeys(self.BUCKETS, 0.0)
        self.in_flight_phases = 0
        self.waiting = dict.fromkeys(self.WAITS, 0.0)
        self.waiting_phase = None
        self.waiting_db = dict.fromkeys(self.WITHIN_DB, 0.0)
        self.waiting_lock = dict.fromkeys(self.LOCK_SPLIT, 0)
        self.reset()

    def reset(self):
        """Start a new minute. In-flight time stays with its flush."""
        self.flushes = 0
        self.phases = 0
        self.total = 0.0
        self.longest = 0.0
        self.spent = dict.fromkeys(self.BUCKETS, 0.0)
        self.slowest = None
        self.slowest_db = None
        self.slowest_lock = None

    def add(self, bucket, seconds, *, phase=False):
        self.in_flight[bucket] += seconds
        self.in_flight_phases += int(phase)

    @contextlib.asynccontextmanager
    async def waited(self, bucket, *, rows=0, live=False):
        """The current flush awaiting ``bucket``; joins `slowest` at `flushed`."""
        if bucket == "set_lock":
            async with self._split_set_lock():
                async with self._waited(bucket, rows=rows, live=live):
                    yield
            return
        async with self._waited(bucket, rows=rows, live=live):
            yield

    @contextlib.asynccontextmanager
    async def _split_set_lock(self):
        from app.tasks.ws_consumer_sessions import checkout_probe

        started = time.monotonic()
        with checkout_probe(time.monotonic) as probe:
            try:
                yield
            finally:
                seconds = time.monotonic() - started
                checkout = (
                    0.0 if probe.checked_out_at is None
                    else max(0.0, min(seconds, probe.checked_out_at - started))
                )
                split = self.waiting_lock
                split["checkout"] += checkout
                split["set"] += seconds - checkout
                split["spans"] += 1
                split["full"] += int(probe.full_at_start)
                split["connects"] += probe.connects
                split["connect"] += probe.connect_s

    @contextlib.asynccontextmanager
    async def _waited(self, bucket, *, rows, live):
        started = time.monotonic()
        try:
            yield
        finally:
            seconds = time.monotonic() - started
            if bucket in self.WITHIN_DB:
                self.within_db(bucket, seconds)
            else:
                self.waiting[bucket] += seconds
            if bucket == "db" and (
                self.waiting_phase is None or seconds > self.waiting_phase[0]
            ):
                self.waiting_phase = (seconds, live, rows)

    def within_db(self, bucket, seconds):
        """Time the current flush spent in ``bucket``, nested inside its `db`."""
        self.waiting_db[bucket] += seconds

    def flushed(self, seconds):
        if self.slowest is None or seconds > self.longest:
            self.slowest = (self.waiting, self.waiting_phase)
            self.slowest_db = self.waiting_db
            self.slowest_lock = self.waiting_lock
        self.waiting = dict.fromkeys(self.WAITS, 0.0)
        self.waiting_phase = None
        self.waiting_db = dict.fromkeys(self.WITHIN_DB, 0.0)
        self.waiting_lock = dict.fromkeys(self.LOCK_SPLIT, 0)
        self.flushes += 1
        self.total += seconds
        self.longest = max(self.longest, seconds)
        self.phases += self.in_flight_phases
        for bucket, spent in self.in_flight.items():
            self.spent[bucket] += spent
        self.in_flight = dict.fromkeys(self.BUCKETS, 0.0)
        self.in_flight_phases = 0

    def timed(self, bucket, method):
        """``method`` (a coroutine function) with its duration added to ``bucket``."""

        @functools.wraps(method)
        async def run(*args, **kwargs):
            started = time.monotonic()
            try:
                return await method(*args, **kwargs)
            finally:
                self.add(bucket, time.monotonic() - started)

        return run

    def line(self):
        rank_commit = max(0.0, self.total - sum(self.spent.values()))
        return (
            f"flush n={self.flushes} total={self.total:.1f}s "
            f"max={self.longest:.1f}s phases={self.phases} "
            f"save={self.spent['save']:.1f}s rank_commit={rank_commit:.1f}s "
            f"publish={self.spent['publish']:.1f}s stamp={self.spent['stamp']:.1f}s"
            f" slowest {self._slowest()}"
        )

    def _slowest(self):
        if self.slowest is None:
            return "-"
        waits, phase = self.slowest
        split = " ".join(f"{name}={waits[name]:.2f}s" for name in self.WAITS)
        if phase is None:
            split = f"{split} db_phase=-"
        else:
            seconds, live, rows = phase
            split = (
                f"{split} db_phase={seconds:.2f}s/"
                f"{'live' if live else 'nonlive'}/{rows}"
            )
        inside = self.slowest_db
        unknown = max(0.0, waits["db"] - sum(inside.values()))
        lock = self.slowest_lock
        nested = " ".join(
            f"db.{name}={inside[name]:.2f}s" + (
                f"[checkout={lock['checkout']:.2f}s "
                f"full_at_start={lock['full']}/{lock['spans']} "
                f"connects={lock['connects']} connect={lock['connect']:.2f}s "
                f"set={lock['set']:.2f}s]"
                if name == "set_lock" else ""
            )
            for name in self.WITHIN_DB
        )
        return f"{split} {nested} db.unknown={unknown:.2f}s"


class _KalshiPriceOwner:
    """#10693 — one consumer run's Kalshi price pipeline, installed lazily.

    The first price phase installs the pipeline on the engine its session is
    bound to (the run's one `ConsumerSessions` engine, #2471) and every later
    phase of the run reuses it; the utility refuses a session from any other
    engine. A run that never writes a price never installs a listener.
    """

    def __init__(self):
        self.pipeline = None
        # Only a successful outer commit pays first-observation admission.
        # Values are always compared in SQL, including after external writers.
        self.committed_outcome_ids: set[int] = set()
        # The existing failed-price delay belongs to the failed whole cohort,
        # not unrelated inputs sharing the consumer's normal flush timer.
        self.lock_retry_until: dict[int, float] = {}
        # #10090: per buffered outcome, when its phase's first lock failure
        # with a KNOWN newer stored row began retrying on the flush cadence.
        # Cleared when the phase commits: one `PRICE_FLUSH_SECONDS` window of
        # cadence retries per write, then the ordinary backoff.
        self.ambiguous_retry_since: dict[int, float] = {}
        # #10090: buffered outcomes whose live phase's short first probe
        # (`SHORT_PROBE_LOCK_TIMEOUT_MS`) was refused. Every later attempt on
        # them takes the ordinary budget; cleared when the phase commits, so a
        # write episode has at most one short probe.
        self.short_probe_refused: set[int] = set()
        # #10090: markets this run saw settle. Their legs never take the held
        # overlay again: the linked settlement writer leaves `last_updated`
        # alone, so no stored row would ever read as newer than the quote.
        self.settled_market_ids: set[int] = set()
        self.ask_ceilings: dict[int, tuple[int, str, float]] = {}
        # #12281/#14790: markets whose SKIP LOCKED rerank skipped a held sibling
        # leg; retried until resolved cleanly (including on quiet books and final drain).
        self.pending_rerank_markets: set[int] = set()
        # #10090 (Argon Rank 3): linked outcomes the refresher's headline read
        # leaves out (`kalshi_headline_aux_ticker`), kept IN PLACE by the
        # consumer with its maps. A live game writes them in its own phase
        # after every live headline phase, ahead of the non-live tail. Empty
        # (a rig, a direct call) keeps each live game one phase, as before.
        self.headline_aux_outcome_ids: set[int] = set()
        # #10090 (Argon Rank 1): outcomes a live write beside the running
        # flush committed during it. A later phase of that flush never writes
        # its OLDER snapshot value for one of them once beside has taken it out
        # of the buffer (a newer tick keeps it there, and that is written).
        # Cleared at each main flush's snapshot.
        self.beside_written: set[int] = set()
        # #10090: the consumer's `_FlushTimings`, when it keeps one.
        self.timings = None
        # #11929: the run's chart-point writer (`utils/stream_history_points`),
        # installed by the consumer; None writes no history point.
        self.stream_history = None
        # #10090: the run's one blend refresh. It may outlive the flush that
        # started it, so the next flush's committed cohort joins it
        # (`admit_fresh`) instead of that flush waiting for it to return. With
        # it: the events it holds (the same-event fence) and the committed
        # events it owes (kept owed if it fails or is cancelled).
        self.stamping = None
        self.stamping_events: set[int] = set()
        self.stamping_fresh: set[int] = set()
        # #10090: flushes that attempted price or owed-stamp work. The cadence
        # spends its once-per-period budget only on these, so an empty timer
        # probe leaves the next accepted winner quote free to start at once.
        self.flush_work = 0
        # #10090: set when a winner leg is buffered, so a flush waiting on a
        # non-live transaction can write live input beside it. The consumer
        # points it at its flush wake (`serve_live_beside`).
        self.input_wake = asyncio.Event()

    async def flush_ask_ceilings(
        self, get_task_session, buffer_lock, blend_refresher, stats, *, final_drain: bool,
    ) -> None:
        from app.tasks.kalshi import record_kalshi_ask_ceilings
        from app.tasks.live_blend_refresh import forget_preview_outcomes
        from app.utils.futures_rank import execute_rerank_with_tracking, rerank_market_field_stmt

        async with buffer_lock:
            pending = dict(self.ask_ceilings)
        if not pending:
            return
        self.flush_work += 1
        by_market_items: dict[int, list[tuple[int, tuple[int, str, float]]]] = {}
        settled_items: list[tuple[int, tuple[int, str, float]]] = []
        for outcome_id, book in pending.items():
            market_id = book[0]
            if market_id in self.settled_market_ids:
                settled_items.append((outcome_id, book))
            else:
                by_market_items.setdefault(market_id, []).append((outcome_id, book))
        if settled_items:
            async with buffer_lock:
                for outcome_id, book in settled_items:
                    if self.ask_ceilings.get(outcome_id) is book:
                        del self.ask_ceilings[outcome_id]
        # #14651: commit one market per short transaction with SKIP LOCKED and a
        # tight lock timeout so ask-ceiling writes always yield and never hold
        # locks across multiple markets against the stream's main write.
        for market_id, market_items in sorted(by_market_items.items()):
            offers = {ticker: ask for _oid, (_mid, ticker, ask) in market_items}
            market_withdrawn: list[int] = []
            locked_ids: set[int] = set()
            committed_session = None
            rerank_skipped = False
            try:
                async with get_task_session() as session:
                    if not final_drain:
                        await session.execute(
                            SET_LOCK_TIMEOUT_SQL,
                            {"ms": lock_timeout_value(ASK_CEILING_LOCK_TIMEOUT_MS)},
                        )
                    observations = await record_kalshi_ask_ceilings(
                        session,
                        market_id,
                        offers,
                        observed_at=datetime.now(timezone.utc),
                        changed_only=True,
                        skip_locked=not final_drain,
                        locked_outcome_ids=locked_ids if not final_drain else None,
                    )
                    if observations:
                        market_withdrawn.extend(observations)
                        if final_drain:
                            rerank_res = await session.execute(rerank_market_field_stmt(market_id))
                            stats["ranks_rederived"] += int(getattr(rerank_res, "rowcount", 0) or 0)
                        else:
                            updated_cnt, skipped_markets = await execute_rerank_with_tracking(
                                session, [market_id], skip_locked=True,
                            )
                            stats["ranks_rederived"] += updated_cnt
                            rerank_skipped = market_id in skipped_markets
                        queue_market_change(
                            session,
                            market_id=market_id,
                            source="kalshi",
                            outcome_observed_at=observations,
                        )
                        committed_session = session
            except Exception as exc:
                if not final_drain and is_lock_timeout(exc):
                    logger.info(
                        "Kalshi WS: ask ceiling write yielded on lock timeout (market_id=%s)",
                        market_id,
                    )
                    continue
                stats["errors"] += 1
                logger.exception("Kalshi WS: ask ceiling write deferred")
                continue
            if market_withdrawn:
                forget_preview_outcomes(blend_refresher, market_withdrawn)
            async with buffer_lock:
                for outcome_id, book in market_items:
                    if (
                        (final_drain or outcome_id in locked_ids)
                        and self.ask_ceilings.get(outcome_id) is book
                    ):
                        del self.ask_ceilings[outcome_id]
                if observations:
                    if rerank_skipped:
                        self.pending_rerank_markets.add(market_id)
                    else:
                        self.pending_rerank_markets.discard(market_id)
            if committed_session is not None:
                await blend_refresher.publish_market_changes(committed_session)

    async def flush_pending_reranks(
        self, get_task_session, buffer_lock, stats, *, final_drain: bool,
    ) -> bool:
        """Retry markets whose sibling row lock deferred whole-field reranking (#12281/#14790)."""
        from app.utils.futures_rank import execute_rerank_with_tracking

        async with buffer_lock:
            target_markets = sorted(self.pending_rerank_markets)
        if not target_markets:
            return True
        self.flush_work += 1
        try:
            async with get_task_session() as session:
                if not final_drain:
                    await session.execute(
                        SET_LOCK_TIMEOUT_SQL,
                        {"ms": lock_timeout_value(ASK_CEILING_LOCK_TIMEOUT_MS)},
                    )
                updated_cnt, skipped_markets = await execute_rerank_with_tracking(
                    session, target_markets, skip_locked=not final_drain,
                )
                stats["ranks_rederived"] += updated_cnt
        except Exception as exc:
            if not final_drain and is_lock_timeout(exc):
                logger.info(
                    "Kalshi WS: deferred rerank yielded on lock timeout (%d markets)",
                    len(target_markets),
                )
                return False
            stats["errors"] += 1
            logger.exception("Kalshi WS: deferred rerank failed (%d markets)", len(target_markets))
            return False
        resolved_markets = set(target_markets) - skipped_markets
        async with buffer_lock:
            self.pending_rerank_markets.difference_update(resolved_markets)
            self.pending_rerank_markets.update(skipped_markets)
        return not (final_drain and skipped_markets)

    def held_events(self, refresher):
        """#10090 — the events the run's refresh is still stamping.

        Its own fence (`holding_event_ids`) once it reports one — whole: the
        call also stamps owed events it takes after it started (#10090,
        `window.debt`), which ``stamping_events`` never lists; until then,
        everything it was started with or admitted (``stamping_events``).
        """
        reader = getattr(refresher, "holding_event_ids", None)
        holding = reader() if reader is not None else None
        if holding is None:
            return self.stamping_events
        return set(holding)

    async def join_stamp(self, refresher, *, cancel=False):
        """Wait for the run's blend refresh, if any, and retrieve its outcome.

        A repeated cancellation cannot let the task escape: it is recorded,
        the refresh is cancelled and joined, then the cancellation propagates.
        """
        stamping = self.stamping
        if stamping is None:
            return
        if not stamping.done():
            # #10090: the running call keeps admitting later cohorts; a join is
            # a lifecycle drain, so close its door first (bounded by what is
            # already queued, never by a later arrival).
            stop = getattr(refresher, "stop_admitting", None)
            if stop is not None:
                stop()
        if cancel and not stamping.cancelling():
            stamping.cancel()
        interrupted = None
        while not stamping.done():
            try:
                await asyncio.wait({stamping})
            except asyncio.CancelledError as exc:
                interrupted = exc
                if not stamping.cancelling():
                    stamping.cancel()
        fresh = self.stamping_fresh
        self.stamping = None
        self.stamping_events = set()
        self.stamping_fresh = set()
        if stamping.cancelled() or stamping.exception() is not None:
            # Also covers cancellation before refresh's first turn, before
            # it has taken these committed IDs into its own debt sets.
            refresher.adopt_pending(fresh)
            if not stamping.cancelled():
                logger.error(
                    "Kalshi WS: blend refresh raised after its write committed",
                    exc_info=stamping.exception(),
                )
        if interrupted is not None:
            raise interrupted

    async def phase(self, session, phase, *, force_observation=False, forced_ids=()):
        """Yield `PriceRunResult`s for one phase. Consume in `aclosing`.

        `forced_ids` are written even when the row already holds the value
        (#10090: a held quote's landing write, see the caller).

        A successful phase is exhausted by its caller. A caller error closes
        this iterator (and the utility's) before the session rolls back.
        """
        from app.utils.kalshi_price_pipeline import install_kalshi_price_pipeline

        started = time.monotonic()
        try:
            if self.pipeline is None:
                self.pipeline = install_kalshi_price_pipeline(session.bind)
            async with contextlib.aclosing(
                self.pipeline.iter_phase(
                    session,
                    {
                        oid: (
                            *values,
                            force_observation
                            or oid in forced_ids
                            or oid not in self.committed_outcome_ids,
                        )
                        for oid, values in phase.items()
                    },
                )
            ) as results:
                async for result in results:
                    yield result
        finally:
            if self.timings is not None:
                seconds = time.monotonic() - started
                self.timings.add("save", seconds, phase=True)
                if not _WRITING_BESIDE.get():
                    self.timings.within_db("save", seconds)

    async def skip_locked(self, session, phase, *, forced_ids=()):
        """#10090: the ids of `phase` whose row another transaction holds.

        Locks, in phase order and SKIP LOCKED, every row the phase's UPDATEs
        would write (`kalshi_skip_locked_stmt`, the same predicate and the
        same first-observation forcing as `phase`), so they then find their
        rows already held. Returns the skipped ids, explicitly.
        """
        from app.utils.kalshi_price_statement import kalshi_skip_locked_stmt

        result = await session.execute(kalshi_skip_locked_stmt(
            (oid, *values[:3], oid in forced_ids or oid not in self.committed_outcome_ids)
            for oid, values in phase.items()
        ))
        return {row.id for row in result.all()}

    @staticmethod
    def writing_beside():
        """#10090 — the calling task's prices are written beside its flush's
        own transaction (`serve_live_beside`). That task's context only."""
        _WRITING_BESIDE.set(True)

    def waited(self, bucket, **phase):
        """#10090 — this flush's own await, when timed (`_FlushTimings.waited`)."""
        if self.timings is None or _WRITING_BESIDE.get():
            return contextlib.nullcontext()
        return self.timings.waited(bucket, **phase)

    def close(self):
        if self.pipeline is not None:
            self.pipeline.close()


def _owns_kalshi_price_lifetime(consumer):
    """#10693 — close the run's price listener after the consumer has returned.

    Sits INSIDE `owns_consumer_sessions`: the consumer's whole body — its final
    drain, hand-off and loop reaping — finishes first, then the listener is
    removed, then the outer owner disposes the engine. Reversed, the engine
    would be disposed with the listener still installed on it.
    """

    @functools.wraps(consumer)
    async def run(*args, **kwargs):
        prices = _KalshiPriceOwner()
        try:
            return await consumer(*args, prices=prices, **kwargs)
        finally:
            prices.close()

    return run


#: #10090: a game contract's price is its last trade while that trade sits
#: strictly inside the live book (`handle_ticker`); a trade at the bid or the
#: ask keeps the midpoint. "0" restores the midpoint always.
KALSHI_WS_GAME_LAST_TRADE = os.getenv("KALSHI_WS_GAME_LAST_TRADE", "1").strip() != "0"


def _is_team_game_ticker(ticker: str) -> bool:
    """A team-sport game contract (``KXNFLGAME-...``): its series ends in GAME.
    Tennis matches (``...MATCH-``) are excluded: their bundled pairs need
    current-book proof, which a trade price fails (11/01 20:34Z: 15-28 s
    na_proof waits on Challenger matches; G4F76 rolled back)."""
    series = ticker.split("-", 1)[0]
    return series.endswith("GAME")


def _kalshi_slate_event_window():
    """The events whose Kalshi markets the socket subscribes to.

    Live, scheduled within 6 h (a 2 h window drew Kalshi 429s on 2026-11-01;
    docs/live-settings.md),
    and (#9484) an open market on a recently suspended event — see
    `app.tasks.ws_slate`. A function rather than inline so the real-Postgres
    contract reads the shipped expression.
    """
    from sqlalchemy import and_, or_, text

    from app.models.models import Event
    from app.tasks.ws_slate import suspended_open_market_arm

    return or_(
        Event.status == "live",
        and_(
            Event.status == "scheduled",
            Event.commence_time.isnot(None),
            Event.commence_time <= text("NOW() + INTERVAL '6 hours'"),
        ),
        suspended_open_market_arm(),
    )


#: #10090 — how long a replacement client must have been connected before its
#: predecessor stops reading. Both carry the shared tickers meanwhile; ticker
#: ownership (`_KalshiClient`) keeps one writer per ticker at every instant.
SUCCESSOR_OVERLAP_SECONDS = 5.0

#: #10090 — how long a retiring client may take to drain callbacks it already
#: accepted before it is cancelled like the old recycle did.
RETIRE_DRAIN_SECONDS = 30.0

#: #10090 — how long a connected client may go without Kalshi acknowledging
#: every channel it subscribed before the next refresh rebuilds the run. A
#: rejected subscription rebuilds at once; either way the socket may be silent.
SUBSCRIBE_ACK_DEADLINE_SECONDS = 30.0


def kalshi_direct_book_enabled() -> bool:
    """#10090 — ``KALSHI_WS_DIRECT_BOOK=1`` streams order books for the live
    winner legs (`KalshiWebSocket.set_book_tickers`). Off by default; unset or
    ``0`` is the undo, back to ticker summaries alone."""
    return os.getenv("KALSHI_WS_DIRECT_BOOK", "0").strip() == "1"


def kalshi_book_max_tickers() -> int:
    """#10090 — the bound on order books streamed at once. A live tennis
    match alone sent ~60 book deltas a second (Zverev–Wu, 10/09), so the
    population is the LIVE events' winner legs, capped here."""
    try:
        return max(0, int(os.getenv("KALSHI_WS_BOOK_MAX_TICKERS", "200")))
    except ValueError:
        return 200


#: #10090 — how recent a winner leg's accepted quote must be for a started,
#: unresolved, not-``live`` event to share the live games' delivery priority
#: (`load_quote_priority_event_ids`). Three admission rereads (30 s each).
QUOTE_PRIORITY_EVIDENCE_SECONDS = 90.0


def _kalshi_quote_priority_window(starting_within_seconds: float = 0.0):
    """#10090 — the events a recent winner quote may lift to live priority.

    Moller–Pereira (event 15327169, 10/09): ``suspended``, no score, both
    winner contracts active and trading, admitted by the slate's suspended arm
    — yet only ``status == 'live'`` filled the live set, so its quotes waited
    behind the flush budget and never got a book. Started by schedule, inside
    the suspended arm's age floor, market not resolved, and still
    ``scheduled``/``suspended``: a completed/cancelled event, or a settled
    market, never qualifies. The event's status is never written from here.

    ``starting_within_seconds`` widens ONLY the start clause, to events whose
    scheduled start is that close: the caller reads when the next one starts
    and still lifts only rows whose start has passed (`quote_priority_starts_in`).
    """
    from sqlalchemy import and_, or_, text

    from app.models.models import Event, FuturesMarket
    from app.tasks.ws_slate import SUSPENDED_SLATE_MAX_AGE_HOURS

    return and_(
        Event.status.in_(("scheduled", "suspended")),
        Event.commence_time <= (
            text(f"NOW() + INTERVAL '{math.ceil(starting_within_seconds)} seconds'")
            if starting_within_seconds > 0 else text("NOW()")
        ),
        Event.commence_time >= text(
            f"NOW() - INTERVAL '{int(SUSPENDED_SLATE_MAX_AGE_HOURS)} hours'"
        ),
        or_(
            FuturesMarket.status.is_(None),
            FuturesMarket.status != "resolved",
        ),
    )


def quote_priority_starts_in():
    """#10090 — seconds until the event's scheduled start, on the DATABASE's
    clock (the one `_kalshi_quote_priority_window` tests); ``<= 0`` once it
    has started."""
    from sqlalchemy import func

    from app.models.models import Event

    return func.extract("epoch", Event.commence_time - func.now())


def recently_quoted_event_ids(quoted_at, now, window=QUOTE_PRIORITY_EVIDENCE_SECONDS):
    """#10090 — drop expired quote evidence IN PLACE; return the events left."""
    for event_id in [e for e, at in quoted_at.items() if now - at > window]:
        del quoted_at[event_id]
    return set(quoted_at)

#: #10090 — open-contract connections a changed scope may hold beyond the
#: packed minimum before the run takes the full rebuild instead.
OPEN_CONTRACT_EXTRA_CONNECTIONS = 2
#: #10090: open-contract scope rows read, and mapped, per loop turn.
OPEN_CONTRACT_READ_PARTITION = 2000


class _KalshiClient:
    """#10090 — one Kalshi connection and the exact tickers it subscribed.

    ``predecessor`` is the client a make-before-break replacement takes over
    from; until it retires the two are each other's ``pair`` and share
    ``lifecycle_seen`` and ``pair_lock``, so a settlement both deliver is
    handled once and sibling settlements never run concurrently.
    """

    __slots__ = (
        "sock", "task", "tickers", "kind", "predecessor", "pair", "lifecycle_seen",
        "pair_lock",
    )

    def __init__(self, sock, tickers, kind):
        self.sock = sock
        self.task = None
        self.tickers = frozenset(tickers)
        self.kind = kind
        self.predecessor = None
        self.pair = None
        self.lifecycle_seen = None
        # Serializes the pair's settlement writes, as one socket's dispatch did.
        self.pair_lock = None


def plan_stable_shards(current, scope, per_connection=None, extra=0, busy=()):
    """#10090 — keep, replace, start or retire clients for a changed scope.

    ``current`` lists each steady client's subscribed tickers. A client whose
    tickers left scope keeps its connection while any of them remain (their
    frames are no longer mapped) and is retired once none do. New tickers go
    to ONE replacement — the client with the most room, which also sheds its
    dead tickers — and any overflow to new connections, so a removal never
    re-deals every shard. ``per_connection=None`` is the single game client.
    ``busy`` clients are mid-handoff and are never replaced or retired.

    Returns ``(keep, replace, start, retire)`` — indexes, ``{index: tickers}``,
    new ticker sets, indexes — or None when the result would exceed the packed
    minimum by more than ``extra`` connections (the caller rebuilds instead).
    """
    import math

    scope = frozenset(scope)
    live = [frozenset(tickers) & scope for tickers in current]
    carried = frozenset().union(*live) if live else frozenset()
    added = sorted(scope - carried)
    retire = [index for index, tickers in enumerate(live) if not tickers]
    if any(index in busy for index in retire):
        return None
    candidates = [index for index, tickers in enumerate(live) if tickers]
    replace, start = {}, []
    if added:
        size = None if per_connection is None else max(1, int(per_connection))
        choices = [
            index for index in candidates
            if index not in busy and (size is None or len(live[index]) < size)
        ]
        if size is None and candidates and not choices:
            return None
        rest = added
        if choices:
            index = min(choices, key=lambda i: (len(live[i]), i)) if size else max(
                choices, key=lambda i: (len(live[i]), -i),
            )
            room = len(rest) if size is None else size - len(live[index])
            replace[index] = live[index] | frozenset(rest[:room])
            rest = rest[room:]
        step = size or max(1, len(rest))
        start = [frozenset(rest[i:i + step]) for i in range(0, len(rest), step)]
    keep = [index for index in candidates if index not in replace]
    if per_connection is None:
        needed = 1 if scope else 0
    else:
        needed = math.ceil(len(scope) / max(1, int(per_connection)))
    if len(keep) + len(replace) + len(start) > needed + extra:
        return None
    return keep, replace, start, retire


def _packed(groups, max_rows, max_groups=None, key=None):
    """Consecutive whole ``groups`` merged into phases of at most ``max_rows``
    rows and ``max_groups`` groups.

    #10090 — with ``key``, groups with different keys never share a phase;
    each key fills its own open phase, and phases keep the order they opened
    in (the first group of each). Without it, every group has one key.
    """
    phases, open_phases = [], {}
    for group in groups:
        slot = open_phases.get(None if key is None else key(group))
        if slot is not None and (
            len(phases[slot[0]]) + len(group) > max_rows
            or (max_groups is not None and slot[1] >= max_groups)
        ):
            slot = None
        if slot is None:
            slot = [len(phases), 0]
            open_phases[None if key is None else key(group)] = slot
            phases.append({})
        phases[slot[0]].update(group)
        slot[1] += 1
    return phases


def linked_first_phases(
    batch, market_id_by_outcome, event_id_by_outcome, pending_events=(),
    live_events=None, pending_events_fenced=False, tail_event_by_outcome=None,
    headline_aux=(),
):
    """Publish independent games separately, followed by unrelated contracts.

    #10640 put all linked games before futures/props. #10655 also lets a
    completed game's phase commit and refresh before a different game's
    later writes. A phase contains whole markets and every market connected
    through a shared event, transitively: never publish a partial game cut.

    Use the known subscription map, including siblings without a buffered
    tick, so sparse arrivals cannot split an event's markets. Preserve batch
    order within each component and first-seen order between components.
    Unknown market membership retains the original single transaction.
    If a refresh is already owed for an event this batch writes, retain the
    all-games phase: refresh() also drains that debt, so splitting could stamp
    a later game before its new price is written and throttle its actual new
    reading. #10728 — debt owed ONLY to events with no price in this batch (a
    quiet game's held stamp) keeps the split: its price is already stored, so
    the first phase's refresh paying it early stamps nothing unwritten, and
    joining would put every game behind the slowest one and defeat the live
    first plan and its budget below. Any overlap, mixed or not, joins unless
    the caller fences unfinished cohorts out of each refresh explicitly.
    This only plans phases; the existing flush owns SQL, retry and publish.

    #10090 — with ``live_events`` (the run's live event ids; ``None`` keeps
    the plan above), each game holding a live event is its own phase, FIRST,
    in batch order. Every other game is packed whole (at most
    `NONLIVE_PHASE_MAX_GAMES` per phase), and futures/props whole markets at a
    time, into phases of at most `NONLIVE_PHASE_MAX_ROWS` rows, in
    batch order — oldest buffered first, so a budget-deferred tail
    (`flush_budget_spent`) is the head of the next flush's non-live work.

    #10090 — ``tail_event_by_outcome`` (the full owner map, known props
    included) keeps a live game's futures/props markets out of phases holding
    any other event's or unrelated contracts: one lock timeout rolls back its
    whole phase (production v5771, 2026-10-17 22:52:49–22:54:07Z: 131 lock
    timeouts held a live game's total-points lines ~78 s behind futures in
    the same 200-row phases). They stay non-live tail work: same budget,
    preemption and stamp cohort, at their batch-order position.

    #10090 (Argon Rank 3) — ``headline_aux``: a live game's outcomes the
    refresher's headline read leaves out (`kalshi_headline_aux_ticker`). Each
    live game's other outcomes are its headline phase; these, whole markets,
    are its live-aux phase. Every live headline phase comes first, then the
    live-aux phases, then the non-live tail: one game's long prop board
    (production 2026-10-30 00:20Z: `db_phase=1.64s/live/140`) no longer holds
    another live game's headline. They stay live work — never budget-deferred
    or preempted — and keep their event's cohort, so the event is not stamped
    until both of its phases have committed.
    """
    if not batch or any(market_id_by_outcome.get(oid) is None for oid in batch):
        return [batch]

    parent = {}

    def root(market):
        parent.setdefault(market, market)
        while parent[market] != market:
            parent[market] = parent[parent[market]]
            market = parent[market]
        return market

    first_market_by_event = {}
    for oid, event in event_id_by_outcome.items():
        market = market_id_by_outcome.get(oid)
        if event is None or market is None:
            continue
        first = first_market_by_event.setdefault(event, market)
        parent[root(market)] = root(first)

    games, rest = {}, {}
    for oid, entry in batch.items():
        market = market_id_by_outcome[oid]
        if market in parent:
            games.setdefault(root(market), {})[oid] = entry
        else:
            rest[oid] = entry
    if games and not pending_events_fenced and not set(pending_events).isdisjoint(
        event_id_by_outcome.get(oid) for oid in batch
    ):
        # Preserve batch order in the original single game transaction.
        games = {None: {oid: entry for oid, entry in batch.items() if oid not in rest}}
    if live_events is None:
        phases = list(games.values())
        if rest:
            phases.append(rest)
        return phases

    live, other = [], []
    for game in games.values():
        holds_live = any(event_id_by_outcome.get(oid) in live_events for oid in game)
        (live if holds_live else other).append(game)
    if headline_aux and live:
        headline, auxiliary = [], []
        for game in live:
            aux = {oid: entry for oid, entry in game.items() if oid in headline_aux}
            if len(aux) < len(game):
                headline.append(
                    {oid: entry for oid, entry in game.items() if oid not in aux}
                )
            if aux:
                auxiliary.append(aux)
        live = headline + auxiliary
    markets = {}
    for oid, entry in rest.items():
        markets.setdefault(market_id_by_outcome[oid], {})[oid] = entry

    def live_owner(market):
        if tail_event_by_outcome is None:
            return None
        return next((
            event for event in map(tail_event_by_outcome.get, market)
            if event is not None and event in live_events
        ), None)

    return (
        live
        + _packed(other, NONLIVE_PHASE_MAX_ROWS, NONLIVE_PHASE_MAX_GAMES)
        + _packed(markets.values(), NONLIVE_PHASE_MAX_ROWS, key=live_owner)
    )


@owns_consumer_sessions("kalshi")
@_owns_kalshi_price_lifetime  # #10693: inside, so the engine is disposed last
async def _run_kalshi_ws_consumer(*, sessions, prices):
    """Main WebSocket consumer loop.

    1. Load linked Kalshi market tickers from DB
    2. Connect to WS and subscribe to ticker + lifecycle channels
    3. Buffer price updates, flush every 2s
    4. Process settlements immediately
    """
    from sqlalchemy import select, update, text, and_
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.models import (
        Event, FuturesMarket, FuturesOutcome,
    )
    from app.services.kalshi_ws import KalshiWebSocket
    from app.tasks.kalshi import _kalshi_yes_probability
    from app.tasks.live_blend_refresh import (
        HeldRowQuotes, LiveBlendRefresher, TailReceipts, adopt_handed_off, event_ids_for_outcomes,
        LOOP_REAP_TIMEOUT_S, OwedChartCustody, hand_off_pending, reap_stopped_loops,
        run_flush_cadence,
    )
    from app.tasks import ws_admission, ws_open_contracts
    from app.tasks.ws_admission import (  # #9418
        unadmitted_live_events, watch_for_unadmitted_live_events,
    )
    from app.tasks.ws_liveness import report as _report_liveness
    from app.tasks.ws_open_contracts import (  # #9484
        grade_open_contract_leg, kalshi_open_contract_stmt,  # #10022
        lifecycle_state, lifecycle_verdict, open_contract_bridge_event_stmt,
        open_contract_channels, open_contract_event_bridge,
        open_contract_event_candidates, open_contract_prices_enabled,
        open_contract_settlement_enabled, open_contract_ticker_map,
        prepared_shard_indexes, shard_tickers,
    )
    from app.utils.futures_rank import rerank_market_fields_stmt  # #6598
    from app.utils.kalshi_exact_trace import ExactKalshiTrace

    # #10090: an invalid override fails here, before the slate or a socket.
    flush_period, blend_floor, failed_retry, flush_budget = kalshi_flush_cadence()

    # A START exists even when slate loading never finishes or selects nothing.
    exact_trace = None
    with contextlib.suppress(Exception):
        exact_trace = ExactKalshiTrace.from_env(os.environ, run=None)
    # #10090 amendment P: an armed trace bridges this pid's clock to the DB's.
    with contextlib.suppress(Exception):
        from app.utils.clock_bridge import attach

        attach(exact_trace, "kalshi")

    # #2471: one engine for this run, a fresh session per operation; the
    # decorator disposes it after the final drain. Same call shape as the
    # task factory, so every site below is unchanged.
    get_task_session = sessions.session

    api_key_id = os.getenv("KALSHI_API_KEY_ID")
    has_key = os.getenv("KALSHI_RSA_PRIVATE_KEY") or os.getenv("KALSHI_PRIVATE_KEY_PATH")

    if not api_key_id or not has_key:
        logger.warning("Kalshi WS: missing credentials, skipping")
        _report_liveness("kalshi", "no_credentials")
        return {"status": "skipped", "reason": "no_credentials"}

    # Q504-b: reported BEFORE the slate query, because a DB handshake that never
    # resolves is one of the two shapes "up and silent" can take, and the arm
    # cannot describe a state it is stuck inside.
    _report_liveness("kalshi", "loading_slate")

    # #9418: the admission floor is measured from here, the previous recycle.
    run_started_at = time.monotonic()

    # Same full admission read at startup and each routine refresh.
    async def read_linked_slate():
        async with get_task_session() as session:
            result = await session.execute(
                select(
                    FuturesMarket.external_id,
                    FuturesMarket.id,
                    FuturesMarket.event_id,
                )
                .join(Event, FuturesMarket.event_id == Event.id)
                .where(
                    FuturesMarket.source == "kalshi",
                    FuturesMarket.event_id.isnot(None),
                    _kalshi_slate_event_window(),
                )
            )
            rows = result.all()
        market_ids = list({row[0]: row[1] for row in rows}.values())
        outcome_rows = []
        if market_ids:
            async with get_task_session() as session:
                outcome_rows = (
                    await session.execute(
                        select(
                            FuturesOutcome.external_id,
                            FuturesOutcome.market_id,
                            FuturesOutcome.id,
                        ).where(
                            FuturesOutcome.market_id.in_(market_ids),
                            FuturesOutcome.external_id.isnot(None),
                        )
                    )
                ).all()
        return rows, outcome_rows

    def linked_scope(rows, outcome_rows):
        return (frozenset(tuple(row) for row in rows),
                frozenset(tuple(row) for row in outcome_rows))

    def linked_maps(rows, outcome_rows):
        """(lifecycle market map, market → event, ticker → ids) for one read."""
        by_ext = {row[0]: row[1] for row in rows}
        # Q460: the linked event behind each market, so a flushed price can be
        # traced back to the card it belongs on and the blend re-stamped there.
        by_market = {row[1]: row[2] for row in rows if row[2] is not None}
        ids = {}
        for ext_id, market_id, outcome_id in outcome_rows:
            ids[ext_id.upper()] = (market_id, outcome_id)
        return by_ext, by_market, ids

    rows, outcome_rows = await read_linked_slate()
    # #10090: the scope this run currently streams. An in-place scope change
    # replaces these values; the maps below are always mutated in place,
    # because the handlers, flush and watchers read them through these objects.
    current = {"linked": linked_scope(rows, outcome_rows), "bridge": {},
               "open_policy": None}

    event_tickers = list({row[0] for row in rows})
    market_id_by_ext: dict[str, int]
    event_id_by_market: dict[int, int]
    ticker_to_ids: dict[str, tuple[int, int]]
    market_id_by_ext, event_id_by_market, ticker_to_ids = linked_maps(
        rows, outcome_rows,
    )
    # Scope and maps own the copied values now. Do not retain the startup
    # result lists and SQLAlchemy row wrappers for this long-lived run.
    del rows, outcome_rows

    market_tickers = list(ticker_to_ids.keys())
    if exact_trace is not None:
        with contextlib.suppress(Exception):
            exact_trace.admission(
                ticker_to_ids, {},
                {oid: event_id_by_market[mid] for mid, oid in ticker_to_ids.values()
                 if mid in event_id_by_market},
                phase="LINKED_SLATE", open_status="UNAVAILABLE_PENDING_ADMISSION",
            )

    # #9484 — every other unsettled Kalshi contract, for PRICES only, on its own
    # connections (`app.tasks.ws_open_contracts`). Never added to
    # `market_id_by_ext` (the lifecycle map) or to `ticker_to_ids` (which the
    # #9418 admission watcher reads as "this event is subscribed"). A failed read
    # costs the arm, never the game slate.
    #
    # Also returns the #9484 EVENT BRIDGE — outcome → event for the admitted
    # game winners whose event is still to be decided (`ws_open_contracts`), so
    # the flush re-stamps their event blend like a slate leg's. Its own read
    # fails on its own: a failed bridge costs the blend re-stamp, never the
    # prices.
    async def read_open_contracts(linked=None) -> tuple[
        dict[str, tuple[int, int]], dict[int, int], bool, bool,
    ]:
        # #10090: a changed-scope refresh excludes the slate it is about to
        # install, not the one the run is still streaming.
        if linked is None:
            linked = ticker_to_ids
        if not open_contract_prices_enabled():
            return {}, {}, False, False
        ids: dict = {}
        candidates: dict = {}
        try:
            async with get_task_session() as session:
                # #10090: ~74k rows, mapped a partition at a time with the loop
                # yielded between. One `.all()` plus two whole-list walks held
                # the Kalshi loop ~0.6 s at every scope refresh (04:34, 04:44,
                # 05:01Z: receipt compositions 590-710 ms late). Both maps are
                # per-row, last row wins, so merging partitions in order is the
                # same answer.
                stream = getattr(session, "stream", None)
                if stream is None:
                    part = (await session.execute(kalshi_open_contract_stmt())).all()
                    ids.update(open_contract_ticker_map(part, linked))
                    candidates.update(open_contract_event_candidates(part, linked))
                else:
                    result = await stream(kalshi_open_contract_stmt().execution_options(
                        yield_per=OPEN_CONTRACT_READ_PARTITION))
                    try:
                        async for part in result.partitions(OPEN_CONTRACT_READ_PARTITION):
                            ids.update(open_contract_ticker_map(part, linked))
                            candidates.update(open_contract_event_candidates(part, linked))
                            await asyncio.sleep(0)
                    finally:
                        await result.close()
        except Exception:
            logger.exception(
                "Kalshi WS: open-contract admission read failed; "
                "streaming the linked slate only this run"
            )
            return {}, {}, True, False
        if not candidates:
            return ids, {}, False, False
        try:
            async with get_task_session() as session:
                admitted = (
                    await session.execute(
                        open_contract_bridge_event_stmt(candidates.values())
                    )
                ).scalars().all()
        except Exception:
            logger.exception(
                "Kalshi WS: open-contract event-bridge read failed; "
                "streaming their prices without the event blend this run"
            )
            return ids, {}, False, True
        return ids, open_contract_event_bridge(candidates, admitted), False, False

    # Read up front ONLY when there is no game slate for the read to delay:
    # production's read takes ~2.8 s, and on the recycle path that would be
    # 2.8 s more of every live game without a socket. Otherwise it runs beside
    # the game socket (`admit_open_contracts` below).
    preread = None
    if not market_tickers:
        preread = await read_open_contracts()
        if exact_trace is not None:
            with contextlib.suppress(Exception):
                exact_trace.admission(
                    ticker_to_ids, preread[0], preread[1], phase="OPEN_PREREAD",
                    open_status=("UNAVAILABLE_READ_FAILED" if preread[2]
                                 else "SELECTED" if open_contract_prices_enabled() else "DISABLED"),
                )
        if not preread[0]:
            logger.info("Kalshi WS: no live/upcoming linked markets")
            _report_liveness("kalshi", "no_markets", legs=0)
            return {"status": "no_markets"}

    logger.info(
        "Kalshi WS: %d tickers (%d events)", len(market_tickers), len(event_tickers),
    )

    stats = {
        "tickers_subscribed": len(market_tickers),
        "price_updates": 0,
        "flushes": 0,
        "settlements": 0,
        "errors": 0,
        # Q491: prices a failed flush put BACK on the buffer instead of dropping.
        # `errors` alone cannot distinguish a retried batch from a lost one.
        "requeued": 0,
        # Q491 repair: the final drain retries instead of requeueing, because
        # nothing runs after it. These two separate "we had to try again" from
        # "we gave up and a price is gone".
        "final_flush_retries": 0,
        "final_flush_dropped": 0,
        # #5411: buffered prices the settled-row guard REFUSED to write. Counted
        # separately from `price_updates` so a refusal is a number and not an
        # absence — "it returned" is not "it wrote" (gotcha #53). A refusal is
        # terminal, not an error: the entry leaves the buffer like any other.
        "settled_declined": 0,
        "repeat_or_settled_declined": 0,
        # #9484: rows a flush wrote whose price and book were already what it
        # stored — written (liveness), but no market invalidation sent.
        "quotes_unchanged": 0,
        # #6598 / CERT-3182: rows whose `rank` a flush corrected. This socket
        # moves `current_probability` faster than anything else in the system
        # and had never heard of the column derived from it, so a favourite
        # changing hands mid-game left the board ordered by the last REST poll.
        # Counted unconditionally — the re-derivation is a no-op on a field that
        # did not cross, so 0 is the healthy reading and absence is the failure.
        "ranks_rederived": 0,
        # #9484: the open-contract arm. `open_contract_prices_written` counts
        # rows that TOOK a price, so "the arm is subscribed" and "the arm is
        # moving stored prices" are two numbers, not one.
        "open_contract_tickers": 0,
        "open_contract_connections": 0,
        "open_contract_admission_error": False,
        "open_contract_prices_written": 0,
        # #10022: open-contract legs the socket GRADED from a lifecycle frame,
        # and boards that grade closed. Frames for an open contract that
        # declared no gradeable side (scalar, "", closed) are counted, not
        # silently skipped — they stay with the REST sweep.
        "open_contract_settlements": 0,
        "open_contract_markets_resolved": 0,
        "open_contract_lifecycle_unverdicted": 0,
        # #9484 event bridge: admitted game-winner outcomes (and their distinct
        # events) whose flushed price re-stamps the event blend. 0 with no
        # error is "no such contract this run", not a failure.
        "open_contract_bridged_outcomes": 0,
        "open_contract_bridged_events": 0,
        "open_contract_bridge_error": False,
        # #10090: buffered prices a periodic flush left for the next one after
        # spending `FLUSH_BUDGET_SECONDS` (non-live phases only). Deferred, not
        # dropped: they stay at the head of the buffer.
        "budget_deferred": 0,
        # #10090: buffered non-live prices a periodic flush left for the next
        # one because a live game had new input waiting (`live_input_waiting`).
        # Deferred like `budget_deferred`, never dropped.
        "live_preempted": 0,
        "live_beside": 0,
        # #10090: buffered prices a periodic flush left for the next one
        # because their event's stamp was still queued or running in the run's
        # refresh. Deferred like `budget_deferred`, never dropped.
        "stamp_fenced": 0,
        # #10090: prices whose live phase's short first probe found a row
        # lock. Retried at the ordinary budget (`short_probe_refused`); not an
        # error and not in `requeued`, which count real failed writes.
        "short_probe_refused": 0,
        # #10090: buffered price rows held back (with their event or market)
        # because another transaction held one of their rows, while the rest
        # of the phase committed. Retried by the next flush, never dropped.
        "price_rows_skipped_locked": 0,
    }

    # -- Buffered price updates --
    # outcome_id → (probability, yes_bid, yes_ask). #8753: the book travels WITH
    # the price it produced, so the row the flush writes is one instant's quote —
    # price and book together — and never a socket price beside a REST book.
    price_buffer: dict[int, tuple[float, float | None, float | None]] = {}
    buffer_lock = asyncio.Lock()
    # Q460: outcome → linked event, for the blend re-stamp after each flush.
    event_id_by_outcome: dict[int, int] = {
        outcome_id: event_id_by_market[market_id]
        for market_id, outcome_id in ticker_to_ids.values()
        if market_id in event_id_by_market
    }
    # #6598 / CERT-3182: outcome → its market, for the field re-rank after each
    # flush. Taken from the subscription map that is already in memory rather
    # than read back per flush — this runs every `PRICE_FLUSH_SECONDS`, and a
    # lookup query on that cadence is a cost the socket does not have to pay.
    market_id_by_outcome: dict[int, int] = {
        outcome_id: market_id for market_id, outcome_id in ticker_to_ids.values()
    }
    # #10090: full outcome/event/market maps still own every price write,
    # lifecycle and market invalidation. Known non-speakers can use the normal
    # tail without joining the event's headline cohort or live priority.
    # Derive from the market ticker already read for admission, with no query.
    _ticker_by_market = {
        market_id: ticker for ticker, market_id in market_id_by_ext.items()
    }
    non_blend_outcome_ids = {
        outcome_id for outcome_id, market_id in market_id_by_outcome.items()
        if kalshi_non_speaking_ticker(_ticker_by_market.get(market_id))
    }
    # #10090 (Argon Rank 3): what the headline read leaves out, filled IN PLACE
    # beside `non_blend_outcome_ids` (phase order only).
    headline_aux_outcome_ids = prices.headline_aux_outcome_ids
    headline_aux_outcome_ids.clear()
    headline_aux_outcome_ids.update(
        outcome_id for outcome_id, market_id in market_id_by_outcome.items()
        if kalshi_headline_aux_ticker(_ticker_by_market.get(market_id))
    )
    # #9484: filled IN PLACE by `admit_open_contracts`, which the handlers and
    # the flush read through these same objects.
    open_contract_ids: dict[str, tuple[int, int]] = {}
    open_contract_outcome_ids: set[int] = set()
    # #10090: the slate's live events, refilled IN PLACE by the #9418 live
    # reread (`load_unadmitted_live_event_ids`, at once and every 30 s). The
    # flush writes their games first and never defers them. Also holds the
    # started, unresolved events whose winner legs are quoting now
    # (`quote_only_event_ids`): priority follows the market, not the status.
    live_event_ids: set[int] = set()
    quote_only_event_ids: set[int] = set()
    # #10090: event id → monotonic time of its last accepted winner-leg quote.
    winner_quoted_at: dict[int, float] = {}
    # #10090: set by a winner leg's first quote in the evidence window for an
    # event outside `live_event_ids`, so the admission reread that may lift it
    # (`load_quote_priority_event_ids`) runs now, not at the next 30 s check.
    # Its later quotes, and an event the read refuses, never set it again.
    admission_wake = asyncio.Event()
    # #10090: set by every accepted linked winner-leg quote, so the flush
    # cadence starts unused budget at once instead of at its next timer phase
    # (`run_flush_cadence`'s opt-in wake). Refused, unmapped, open-contract and
    # prop input never sets it; the actual-work ceiling is the cadence's.
    flush_wake = asyncio.Event()
    # #10090: also the beside writer's wake. It clears it only inside a flush
    # that did actual work, after which the cadence never reads the wake
    # before that flush's period is over (`run_flush_cadence`'s ``not_before``).
    prices.input_wake = flush_wake
    # #10090: the monotonic time the soonest quoting, otherwise-eligible event
    # starts, from the last quote-priority read; the watcher's next reread is
    # due then instead of at the next 30 s check (an event that quotes BEFORE
    # its start keeps its evidence fresh, so its start wakes nothing else).
    # The reread it brings forward decides; this time lifts nothing itself.
    quote_priority_due: list[float | None] = [None]
    flush_timings = _FlushTimings()
    prices.timings = flush_timings
    blend_refresher = LiveBlendRefresher(
        "kalshi", session_factory=get_task_session,  # #2471
        min_refresh_interval_s=blend_floor,
        chart_custody=OwedChartCustody(),  # #11181: no owed chart point is lost
    )
    blend_refresher.held_quotes = HeldRowQuotes()
    await blend_refresher.held_quotes.sample_database_clock(get_task_session)
    # #10090 market previews: a held market's buffered price, published at
    # arrival on its `live:market:<id>` channel (`utils/market_preview`). No
    # database work: the ids are this run's maps, the settled test is the
    # run's own `prices.settled_market_ids`, Redis is the refresher's client.
    # Reached through the refresher, like `held_quotes`: no new name.
    from app.utils.market_preview import MarketPreviewPublisher

    blend_refresher.market_preview = MarketPreviewPublisher(
        "kalshi", lambda: blend_refresher._client(),
        refused=lambda market_id: market_id in prices.settled_market_ids,
    )
    # #11929: chart history points from the committed flush (never from the
    # preview above). Off unless `STREAM_HISTORY_POINTS` names this venue; the
    # run's settled markets are refused, as the preview refuses them.
    from app.utils.stream_history_points import StreamHistoryPoints

    stream_history = prices.stream_history = StreamHistoryPoints(
        "kalshi", refused_market=lambda market_id: market_id in prices.settled_market_ids,
    )
    blend_refresher.stream_history = stream_history
    # #11929 27-B: observed spans (a span, not a row). Off unless
    # `STREAM_OBSERVED_SPANS` names kalshi and its move points are on. Spans a
    # dead run left open are closed at the venue heartbeat before this run
    # opens any of its own.
    from app.utils.stream_observed_spans import ObservedSpans

    observed_spans = ObservedSpans("kalshi")
    if observed_spans.enabled:
        await observed_spans.recover(get_task_session)
    # #10090: when this arm is the named preview source, claim its display
    # epoch before any frame (`LiveBlendRefresher.claim_preview_display`).
    if getattr(blend_refresher, "preview", False):
        await blend_refresher.claim_preview_display()
    # #10090 — the receipt Polymarket has carried since #837: every accepted
    # input is marked (seq, receive instant) as it is buffered, so the
    # per-minute delivery receipt can say what this game received and which
    # published revision carried it. Keyed like `price_buffer`.
    tail_receipts = TailReceipts("kalshi")
    blend_refresher.receipts = tail_receipts
    # #10090 decision J: `confirmed_at` for this venue's events, written to
    # Redis on the refresher's own client (`app.utils.confirmed_at`).
    from app.utils.confirmed_at import ConfirmedAt
    tail_receipts.confirmed = ConfirmedAt("kalshi", client=getattr(blend_refresher, "_client", None))
    # #10090 R1: inputs the headline read leaves out never join the trail.
    # The live set objects, so a re-scope's in-place refill is read.
    tail_receipts.trail_excluded = (headline_aux_outcome_ids, non_blend_outcome_ids)
    # #10702: disabled without exact targets AND a short absolute expiry.
    # One budget for this run, including its existing open-contract sockets.
    if exact_trace is not None:
        tail_receipts.run = exact_trace.run
    tail_receipts.exact_trace = exact_trace
    input_marks: dict = {}
    from app.utils.kalshi_primary_quote import PrimaryQuoteCustody
    primary_quote_custody = PrimaryQuoteCustody()
    # Optional DNPL observations only: same quote retains continuity, while
    # changes/invalidity/reconnection end it. Never durable write debt.
    observation_continuity = {}
    # One disposable same-BBO observation per eligible outcome. These never
    # enter price_buffer, primary quote custody, held quotes or final-drain debt.
    book_observation_pending = {}
    book_observation_wake = asyncio.Event()
    # #10090: the steady game clients (see "Connections" below), declared
    # here because the bundled-pair proof readers iterate them.
    game_clients: list[_KalshiClient] = []
    # The bundled Challenger pair's current-book proof is installed on the
    # refresher BEFORE adoption or any refresh path can stamp (lane1b P1):
    # a refresh without it would stamp the pair with no book proof.
    def steady_book_midpoint(ticker):
        if not isinstance(ticker, str) or ticker not in ticker_to_ids:
            return None
        market_id = ticker_to_ids[ticker][0]
        if market_id in prices.settled_market_ids:
            return None
        values = []
        for client in game_clients:
            if (ticker not in client.tickers or client.task is None or client.task.done()):
                continue
            value = client.sock.current_book_midpoint(ticker)
            if value is not None:
                values.append(value)
        # Conflicting handover sockets are not interchangeable proof.
        return values[0] if values and all(v == values[0] for v in values) else None
    def steady_book_primary_price(ticker):
        if not isinstance(ticker, str) or ticker not in ticker_to_ids:
            return None
        market_id = ticker_to_ids[ticker][0]
        if market_id in prices.settled_market_ids:
            return None
        values = []
        for client in game_clients:
            if (ticker not in client.tickers or client.task is None or client.task.done()):
                continue
            value = client.sock.current_book_primary_price(ticker)
            if value is not None:
                values.append(value)
        return values[0] if values and all(v == values[0] for v in values) else None
    def steady_primary_input(row, held_quotes=None, *, overlaid=False, receipt=False):
        ticker = getattr(row, "external_id", None)
        if ticker not in ticker_to_ids or ticker_to_ids[ticker][0] in prices.settled_market_ids:
            return None
        found = []
        for client in game_clients:
            if ticker not in client.tickers or client.task is None or client.task.done():
                continue
            entry = client.sock.current_primary_input(ticker)
            if entry is not None:
                found.append(entry)
        # Different input generations are not interchangeable, even at one price.
        if not found or any(entry != found[0] for entry in found):
            return None
        if primary_quote_custody.eligible(row, found[0], held_quotes, overlaid=overlaid):
            return found[0][1]
        # #10090 DNPL: a receipt composition's row is the received input itself.
        if receipt and primary_quote_custody.received_now(row, found[0]):
            return found[0][1]
        return None
    def steady_book_signature(ticker):
        # #11317 P2: every in-memory input the bundled proof reads for this
        # ticker, compared (never interpreted) by the refresher: a refused
        # pair is read again only once one of these differs. The stored row
        # is not here; a new stored price reaches the refresher as a batch.
        # The midpoint is its own term: the two-leg devig proves each leg on
        # it, and an ask-only primary price can already equal the midpoint
        # that later appears.
        ids = ticker_to_ids.get(ticker) if isinstance(ticker, str) else None
        if ids is None:
            return None
        market_id, oid = ids[0], ids[1]
        socks = tuple(
            (id(client.sock), client.sock.current_book_primary_price(ticker),
             client.sock.current_book_midpoint(ticker),
             client.sock.current_primary_input(ticker))
            for client in game_clients
            if ticker in client.tickers and client.task is not None
            and not client.task.done()
        )
        held = getattr(blend_refresher.held_quotes, "_quotes", None) or {}
        return (
            market_id in prices.settled_market_ids, socks,
            primary_quote_custody.received.get(oid),
            primary_quote_custody.landed.get(oid),
            primary_quote_custody.held.get(oid),
            held.get(oid),
        )
    blend_refresher.current_book_signature = steady_book_signature
    blend_refresher.current_primary_input = steady_primary_input
    blend_refresher.current_book_primary_price = steady_book_primary_price
    blend_refresher.require_current_book_proof = True
    blend_refresher.current_book_midpoint = steady_book_midpoint
    def observation_signature(ticker):
        ids = ticker_to_ids.get(ticker)
        if ids is None or ids[0] in prices.settled_market_ids:
            return None
        # A foreign-SID excursion can restore legacy BBO/primary identity
        # without a new snapshot. Queued observations must retain that proof.
        owners = tuple(
            (id(client.sock), getattr(client.sock, "_primary_generation", None),
             getattr(getattr(client.sock, "_book", None),
                     "_observation_snapshot_sids", {}).get(ticker))
            for client in game_clients
            if ticker in client.tickers and client.task is not None and not client.task.done()
        )
        if len(owners) != 1:
            return None
        return ids, event_id_by_outcome.get(ids[1]), owners, steady_book_signature(ticker)

    def note_observation_continuity(outcome_id, ticker, entry):
        signature = observation_signature(ticker) if entry is not None else None
        if (event_id_by_outcome.get(outcome_id) in blend_refresher.preview_events
                and outcome_id not in non_blend_outcome_ids and signature is not None):
            previous = observation_continuity.get(outcome_id)
            if previous is None or previous[1:] != (entry, ticker, signature):
                observation_continuity[outcome_id] = (object(), entry, ticker, signature)
        else:
            observation_continuity.pop(outcome_id, None)

    # #9462 review: stamps the previous run still owed when it recycled. Its
    # prices are already stored; the first flush below stamps them.
    stats["blend_pending_adopted"] = adopt_handed_off(blend_refresher)
    stats["history_pending_adopted"] = len(getattr(blend_refresher, "_history", ()))

    async def flush_prices(
        flush_started=None, *, final_drain=False, beside=None, beside_stopping=None,
    ):
        """Write buffered price updates to DB — #10640: game markets first.

        Returns False for a non-lock failure (the cadence waits before retrying).
        Lock-failed whole cohorts stay buffered and retain that same retry delay,
        while unrelated phases keep the normal timer. #10090
        ``flush_started`` is this flush's start, for the refresher's floor.

        #10640 — the batch is split by `linked_first_phases`. The game phase is
        written, committed, published, acknowledged and its blends refreshed
        BEFORE the unrelated phase opens its transaction, so a held or failed
        futures/prop write can neither delay nor undo a committed game price.
        Each phase keeps every rule below on its own rows. #10655 separates
        independent games too. #10661: a lock timeout retains its phase and
        permits later independent phases; other failures retain the remaining
        tail. Earlier committed games stay done. ``final_drain`` waits for locks
        as long as Postgres does: the drain has no next flush to retry in.

        ``beside`` (#10090, `serve_live_beside`): this call runs while the
        flush that made it waits on one of its phase transactions, live or
        not. It takes only live games' input, newest whole event first, never
        an outcome, event or market of that flush's unfinished
        ``(outcomes, events, markets)``, which it is given. With no
        such input it stamps only owed debt that includes a live event, those
        events deferred, and it owes no flush budget or timing of its own.
        ``beside_stopping`` is true once that flush is joining it: no further
        whole event starts.
        """
        from app.tasks.kalshi_ws import SHORT_PROBE_LOCK_TIMEOUT_MS, _KalshiHeadlineEvents

        # Winner/source questions commit together. Known props still write and
        # publish, but cannot hold their event's headline stamp or live priority.
        # Final drain retains its full original event-cohort contract.
        cohort_event_ids = _KalshiHeadlineEvents(
            event_id_by_outcome, () if final_drain else non_blend_outcome_ids,
        )
        exact_trace = getattr(tail_receipts, "exact_trace", None)
        # #10090: the run's #11138 overlay, or None (no fast path at all).
        held_quotes = getattr(blend_refresher, "held_quotes", None)
        from app.tasks.live_blend_refresh import _mono

        def owner_fence():
            # #10090 (Argon Rank 1): beside a flush, that flush's stamp fence AS
            # IT IS NOW. A bridge made since this pass began can split a live
            # event across the owner's phases (lane1's R1 on 6f8a33da), and the
            # copy frozen at the pass's start cannot see it. Without the
            # owner's reader (a rig's tuple), the frozen copy.
            return beside[4]() if len(beside) > 4 else beside[1]

        if beside is None and prices.ask_ceilings:
            await prices.flush_ask_ceilings(
                get_task_session, buffer_lock, blend_refresher, stats, final_drain=final_drain,
            )
        if beside is None and prices.pending_rerank_markets:
            await prices.flush_pending_reranks(
                get_task_session, buffer_lock, stats, final_drain=final_drain,
            )
        async with buffer_lock:
            if beside is None:
                batch = dict(price_buffer)
                prices.lock_retry_until = {
                    oid: until for oid, until in prices.lock_retry_until.items()
                    if oid in batch and until > _mono()
                }
                prices.ambiguous_retry_since = {
                    oid: since for oid, since in prices.ambiguous_retry_since.items()
                    if oid in batch
                }
                prices.short_probe_refused.intersection_update(batch)
                prices.beside_written.clear()
            else:
                outcomes, events, markets = beside[:3]
                # #10090 (Argon Rank 1): the owner's in-flight outcomes are no
                # longer most of the buffer. Its live-event outcomes (computed
                # once per owner flush) reject the rest first, before any
                # per-outcome event lookup; without them, the in-flight set.
                first = beside[3] if len(beside) > 3 else None
                batch = {
                    oid: entry for oid, entry in price_buffer.items()
                    if (oid in first if first is not None else oid not in outcomes)
                    and oid not in outcomes
                    and cohort_event_ids.get(oid) in live_event_ids
                    and cohort_event_ids.get(oid) not in events
                    and market_id_by_outcome.get(oid) not in markets
                }
            batch_marks = {
                oid: input_marks[oid] for oid in batch if oid in input_marks
            }
            primary_quote_custody.retain(ids[1] for ids in ticker_to_ids.values())
            batch_primary_inputs = primary_quote_custody.snapshot(batch)
            if getattr(blend_refresher, "preview_events", ()):
                for oid in tuple(observation_continuity):
                    if cohort_event_ids.get(oid) not in blend_refresher.preview_events:
                        observation_continuity.pop(oid, None)
            if exact_trace is not None:
                with contextlib.suppress(Exception):
                    exact_trace.snapshot(batch_marks.values())
        if not batch and beside is not None and not (
            blend_refresher.pending_event_ids() & (set(live_event_ids) - owner_fence())
        ):
            return True
        if not batch:
            # #837 tail — a flush with no new prices still owes the stamps a row
            # lock deferred: those prices are already stored, so waiting for the
            # next venue tick would strand them on a quiet market. Free when
            # nothing is queued (no session is opened). #10090: while an earlier
            # flush's refresh still runs, the debt stays owed for a later flush:
            # two refreshes never share the refresher. Beside a flush (#10090)
            # only a live event's debt brings it here, and that flush's
            # unfinished events stay owed.
            async with prices.waited("stamp_wait"):
                # The drain has no next flush: a running stamp is joined first.
                if prices.stamping is not None and (
                    prices.stamping.done() or final_drain
                ):
                    await prices.join_stamp(blend_refresher)
                if prices.stamping is not None:
                    # #10090 (Argon Rank 2), as Polymarket's quiet flush does:
                    # while it admits, the running call's door takes the due
                    # debt now (a live game's throttled price first), instead
                    # of that debt waiting for the call to return.
                    admit = getattr(blend_refresher, "admit_fresh", None)
                    if admit is not None and not final_drain:
                        admit((), flush_started=flush_started,
                              defer_event_ids=() if beside is None else owner_fence())
                else:
                    owed = blend_refresher.pending_event_ids()
                    if owed and beside is None:
                        prices.flush_work += 1  # owed stamps are actual work
                    fenced = None if beside is None else owner_fence()
                    if fenced is not None:
                        owed = owed - fenced
                    stamp = blend_refresher.refresh_pending(
                        flush_started=flush_started,
                        **({} if fenced is None else {"defer_event_ids": fenced}),
                    )
                    if owed and not final_drain:
                        # #10090: the debt is the run's refresh, as a price
                        # flush's is, so the next flush's fresh cohort joins
                        # it instead of waiting for it to return. The drain
                        # has no next flush and stamps inline.
                        prices.stamping_fresh = set()
                        prices.stamping_events = set(owed)
                        prices.stamping = asyncio.create_task(stamp)
                        try:
                            await asyncio.sleep(0)  # its first turn takes the debt
                        except asyncio.CancelledError:
                            # As a price flush's cancellation: cancelled and
                            # joined; debt it had not taken was never moved.
                            await prices.join_stamp(blend_refresher, cancel=True)
                            raise
                    else:
                        await stamp
            return True
        # Only attempted work spends the cadence budget. A cooled or fenced
        # snapshot with no new held quote is an idle probe: a later input may
        # wake its unused period. Writes, ambiguity reads and stamp attempts
        # retain the existing ceiling; beside work belongs to its main flush.
        work_counted = False

        def count_work():
            nonlocal work_counted
            if beside is None and not work_counted:
                prices.flush_work += 1
                work_counted = True
        # Q491 repair 2 (CERT-659 BLOCK) — THE BUFFER IS DELIBERATELY *NOT*
        # CLEARED HERE. Draining first and putting the batch back on failure
        # only covers the failures you thought to catch, and two rounds of certs
        # found two we had not: `except Exception` never sees `CancelledError`
        # (it is a BaseException), so a recycle cancelling `flush_loop` between
        # the drain and the write lost the batch with `errors=0, requeued=0` —
        # invisible. Entries are now removed ONLY after the write lands, so no
        # failure mode — exception, cancellation, or a hard kill between the two
        # — can lose a price the buffer was holding. Nothing needs to be
        # "put back", because it was never taken away.
        # #10090 (Argon Rank 3): a live game's headline phase, then its
        # live-aux phase. The final drain keeps its whole-game contract.
        headline_aux = (
            () if final_drain else getattr(prices, "headline_aux_outcome_ids", ())
        )

        def aux_phase(phase):
            return bool(headline_aux) and all(oid in headline_aux for oid in phase)

        phases = linked_first_phases(
            batch, market_id_by_outcome, cohort_event_ids,
            pending_events=blend_refresher.pending_event_ids(),
            live_events=live_event_ids,
            pending_events_fenced=True,
            tail_event_by_outcome=event_id_by_outcome,
            headline_aux=headline_aux,
        )
        if beside is not None:
            # The main writer keeps oldest-first progress. Its helper serves
            # the newest whole live event first, so a later quote does not
            # inherit the helper's older buffered tail before the owner joins.
            # Every headline phase still goes before every live-aux phase.
            phases.sort(
                key=lambda phase: (aux_phase(phase), -max(
                    (getattr(batch_marks.get(oid), "seq", 0) for oid in phase),
                    default=0,
                )),
            )
        if not final_drain and live_event_ids and held_quotes is not None:
            # Preserve whole phases and their intra-class order. Give live
            # groups not yet offered a short attempt their first chance before
            # retained normal-budget retries; those retries remain in this flush.
            # Live-aux phases keep their place after every headline phase.
            def first_attempt_order(phase):
                if not any(cohort_event_ids.get(oid) in live_event_ids for oid in phase):
                    return 4
                return 2 * aux_phase(phase) + int(
                    not prices.short_probe_refused.isdisjoint(phase)
                    or any(oid in prices.ambiguous_retry_since for oid in phase)
                )
            phases.sort(key=first_attempt_order)
        # Includes failed/budget-deferred phases until a whole phase commits.
        # Re-resolve through the current map at each launch for late bridges.
        # Beside a flush, that flush's unfinished prices stay unfinished here.
        unfinished_price_ids = set(batch) if beside is None else set(batch) | beside[0]
        # #10090 (Argon Rank 1) — WHAT IS ACTUALLY IN FLIGHT. Every stamp
        # admission and the write beside a phase used to be fenced by ALL of
        # `unfinished_price_ids`: the whole snapshot, 160-220k entries at
        # evening load. A live game whose phase was stamp-fenced or refused
        # stayed in it for the rest of a 3-7 s flush, so its newer quotes could
        # not be written beside and its committed price could not be stamped
        # (Kalshi 15338515, 00:18:40-44Z: held 4.3 s, `fenced` 8-12k/min). For
        # a LIVE event the fence is now the phase inside its transaction
        # (`in_flight_ids`) plus a write split across phases — some of the
        # event committed by this flush (read through the current map, so a
        # late bridge counts), some still unfinished — so no stamp reads a
        # partly written board. A live event wholly in a later phase is stored
        # whole; a write beside it is ordered by `prices.beside_written`. A
        # live game's prop board (`prices.headline_aux_outcome_ids`, which the
        # refresher's read leaves out) never makes a split: its headline is
        # stamped when the headline phase commits, not after the board, and
        # the board's own commit queues no second stamp (A1). A
        # non-live event keeps today's fence: nothing writes it beside, and
        # stamping its debt ahead of its own phase only throttles (#10728).
        in_flight_ids: set[int] = set()
        committed_price_ids: set[int] = set()
        live_candidates = None

        def fence_events():
            if beside is not None:
                # This pass's own unfinished cohorts, and the owner's fence. A
                # live game's unfinished prop board does not hold its stamp
                # (A1): the refresher never reads those rows. The owner's
                # in-flight phase stays fenced whole through `owner_fence`.
                unfinished = (
                    unfinished_price_ids.difference(headline_aux) if headline_aux
                    else unfinished_price_ids
                )
                return cohort_event_ids.events_of(unfinished) | owner_fence()
            live = live_event_ids or ()
            fence, waiting, committed = set(), set(), set()
            owner_map = cohort_event_ids.events
            # An outcome a write beside this flush committed is on the board:
            # committed, never waiting. A newer tick of it is a new write, not
            # part of this snapshot's split, so a live event bridged onto a
            # later phase after beside wrote it is still fenced (R1).
            done_beside = prices.beside_written
            if (
                len(unfinished_price_ids) + len(committed_price_ids)
                + len(done_beside) > len(owner_map)
            ):
                # One pass over the map, as `events_of` takes a large set.
                pairs = (
                    (oid, event) for oid, event in owner_map.items()
                    if oid in unfinished_price_ids or oid in committed_price_ids
                    or oid in done_beside
                )
            else:
                pairs = (
                    (oid, owner_map.get(oid))
                    for oid in (*unfinished_price_ids, *committed_price_ids, *done_beside)
                )
            non_speakers = cohort_event_ids.non_speakers
            unread = getattr(prices, "headline_aux_outcome_ids", ())
            for oid, event in pairs:
                if event is None or oid in non_speakers:
                    continue
                if oid in unfinished_price_ids and oid not in done_beside:
                    if event not in live:
                        fence.add(event)
                    elif oid not in unread:
                        waiting.add(event)
                elif oid not in unread:
                    committed.add(event)
            fence |= waiting & committed
            if in_flight_ids:
                fence |= cohort_event_ids.events_of(in_flight_ids)
            return fence

        def beside_first():
            # The live games' outcomes, once per owner flush (the live set is
            # refilled every 30 s; a bridge made since joins the next flush).
            nonlocal live_candidates
            if live_candidates is None:
                live = live_event_ids
                live_candidates = frozenset(
                    oid for oid, event in cohort_event_ids.events.items() if event in live
                )
            return live_candidates
        had_lock_failure = False
        flush_counted = False
        # #10090: one refresh may cover several committed whole-event phases.
        # Independent writes keep progressing while it runs; receipts are staged
        # only when that task starts. It is the run's (`prices.stamping`): it may
        # have been started by an earlier flush, and may outlive this one.
        queued_events = set()
        queued_marks = {}
        queued_refresh = False
        # A skipped/failed first phase must not starve unrelated prior debt.
        implicit_debt_queued = False
        cancelled = False
        # #10090 — LIVE INPUT PREEMPTS THE NON-LIVE TAIL. A live game's tick
        # that arrived after the snapshot used to wait for every later phase of
        # this flush (up to the whole non-live budget) before the next flush
        # could take it. Once one period has passed and at least one non-live
        # phase has started, a non-live phase is not started while such input
        # waits: the tail stays buffered, at the head, like a budget deferral,
        # and the cadence starts the next flush at once with live games first.
        # Preemption permits one non-live phase; the existing budget still
        # applies. Served hot non-live entries yield to the untouched tail.
        nonlive_started = 0
        # #10090 — LIVE INPUT BESIDE AN IN-FLIGHT TRANSACTION. The
        # preemption above is decided before a non-live phase opens; a live
        # tick arriving once it runs waited for all of it, then for the next
        # flush (production 2026-10-12 21:25:44Z: one 200-row non-live phase
        # held its transaction 3.50 s, save 1.50 s + rerank 2.01 s). Another
        # live game's slow phase held it the same way (Root attempt26). While
        # any periodic phase's transaction is open, other live winner-leg input
        # is written by this same function (``beside``) on its own pooled
        # session and transaction: whole live cohorts, never a row, event or
        # market this flush has not finished, under every rule below. It
        # wakes as the held cadence would: on winner input, when the run's
        # refresh returns, and once a period, so a fenced quote or a floored
        # live stamp still lands before the phase's commit (Root 2146Z). The
        # phase is never rolled back or cut for it, and the writer is joined,
        # never abandoned, before this flush moves past that phase. The join
        # is cooperative: the writer finishes only its in-flight whole event
        # and leaves untouched cohorts buffered for the next flush, so the
        # owner never waits out the writer's whole snapshot (Root attempt26:
        # a held quote's own lock-timeout join inherited that tail).
        beside_task = None
        beside_stop = False
        beside_failed = False

        async def serve_live_beside():
            prices.writing_beside()
            # #10090 (Argon Rank 1): only the phase in its transaction and the
            # events split across phases, not the whole unfinished snapshot.
            in_flight = frozenset(in_flight_ids)
            excluded = (
                in_flight,
                frozenset(fence_events()),
                frozenset(map(market_id_by_outcome.get, in_flight)) - {None},
                beside_first(),
                fence_events,  # the owner's fence as it is at each beside stamp
            )
            while not beside_stop:
                prices.input_wake.clear()
                # Its own clock: the refresher's per-event floor reads it.
                if await flush_prices(
                    _mono(), beside=excluded, beside_stopping=lambda: beside_stop,
                ) is False:
                    return False
                if beside_stop:
                    break
                # Again on new winner input, when the run's refresh returns (it
                # may release a fenced quote or owe a floored stamp), or after
                # one period: the cadence's own probe, which this flush holds.
                wake = asyncio.create_task(prices.input_wake.wait())
                try:
                    running = prices.stamping
                    await asyncio.wait(
                        {wake} if running is None or running.done() else {wake, running},
                        timeout=flush_period, return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    wake.cancel()
                    await asyncio.wait({wake})
            return True

        async def end_beside(*, cancel=False):
            # Lets a running beside write finish (unless cancelled) and joins it.
            nonlocal beside_task, beside_stop, beside_failed
            task, beside_task = beside_task, None
            if task is None:
                return
            beside_stop = True
            prices.input_wake.set()
            if cancel:
                task.cancel()
            interrupted = None
            while not task.done():
                try:
                    await asyncio.wait({task})
                except asyncio.CancelledError as exc:
                    interrupted = exc
                    task.cancel()
            beside_stop = False
            if not task.cancelled():
                if task.exception() is not None:
                    beside_failed = True
                    logger.error(
                        "Kalshi WS: live write beside a phase raised",
                        exc_info=task.exception(),
                    )
                elif task.result() is False:
                    beside_failed = True
            if interrupted is not None:
                raise interrupted

        async def stamp_done(*, cancel=False):
            # Repeated cancellation cannot let a task escape beside the drain.
            async with prices.waited("stamp_wait"):
                await prices.join_stamp(blend_refresher, cancel=cancel)

        async def stamp_start():
            nonlocal queued_refresh
            count_work()
            stamping_fresh = set(queued_events)
            unfinished_events = fence_events()
            # refresh takes implicit debt too. Capture before its first turn.
            # Excluded cohorts remain owed but cannot read a partially written
            # board or hold unrelated whole-game price transactions together.
            prices.stamping_fresh = stamping_fresh
            prices.stamping_events = (
                stamping_fresh | set(blend_refresher.pending_event_ids())
            ).difference(unfinished_events)
            with contextlib.suppress(Exception):
                tail_receipts.stage(list(queued_marks.values()))
            prices.stamping = asyncio.create_task(blend_refresher.refresh(
                stamping_fresh, flush_started=flush_started,
                defer_event_ids=unfinished_events,
            ))
            queued_events.clear()
            queued_marks.clear()
            queued_refresh = False
            await asyncio.sleep(0)

        def stamp_admit():
            # #10090 — a refresh is still running (an earlier game's stamp may
            # be waiting on a row lock or its frame), possibly started by an
            # earlier flush. This newly committed whole cohort joins it on a
            # free stamp worker, on this flush's clock, instead of waiting for
            # it to return. The refresher fences what it refuses; that stays
            # queued for the next launch, exactly as before.
            nonlocal queued_refresh
            admitted = blend_refresher.admit_fresh(
                queued_events,
                flush_started=flush_started,
                marks=list(queued_marks.values()),
                defer_event_ids=fence_events(),
            )
            if not admitted:
                return
            count_work()
            # Joined, fenced and adopted on cancellation with the running task.
            prices.stamping_fresh.update(admitted)
            prices.stamping_events.update(admitted)
            queued_events.difference_update(admitted)
            for oid in [
                oid for oid in queued_marks if cohort_event_ids.get(oid) in admitted
            ]:
                del queued_marks[oid]
            queued_refresh = bool(queued_events)

        def queue_committed(index, phase, written_outcome_ids, *, registered=None):
            nonlocal queued_refresh, implicit_debt_queued
            # #10090 (A1): a live game's prop board (`headline_aux`, empty on
            # the final drain) queues no stamp either. Its commit changes
            # nothing the refresher reads; the game is stamped when its
            # headline phase commits. A non-live game keeps today's cohort.
            # `read` is that rule written once: it decides the linked events,
            # the staged receipt marks (a board-only first phase owes nothing,
            # so it must not open a throttle chain) and the inputs the
            # delivery receipt stops waiting on.
            def read(oid):
                return oid not in headline_aux or cohort_event_ids.get(oid) not in live_event_ids
            blend_outcomes = (
                written_outcome_ids if final_drain else
                (oid for oid in written_outcome_ids
                 if oid not in non_blend_outcome_ids and read(oid))
            )
            if headline_aux and not final_drain:
                # The board's inputs are delivered by its commit: no stamp is
                # owed for them, so the receipts stop waiting for one.
                with contextlib.suppress(Exception):
                    tail_receipts.unowed([
                        batch_marks[oid] for oid in written_outcome_ids
                        if oid in batch_marks and not read(oid)
                    ])
            linked_events = event_ids_for_outcomes(cohort_event_ids, blend_outcomes)
            new_events = linked_events if registered is None else linked_events - registered
            first_ack = registered is None and not implicit_debt_queued
            if first_ack:
                implicit_debt_queued = True
            if first_ack or new_events:
                queued_events.update(new_events)
                queued_marks.update({
                    oid: batch_marks[oid]
                    for oid in written_outcome_ids if oid in batch_marks and read(oid)
                    and (registered is None or cohort_event_ids.get(oid) in new_events)
                })
                queued_refresh = True
            return linked_events

        async def admit_held_phase(index, phase, phase_bounds):
            """#10090 — Kalshi's #11138 overlay: a phase whose price write a
            lock refused is stamped from its received quotes now; its rows stay
            buffered and the ordinary write lands them as before.

            Polymarket's rule on the unchanged helper: each linked winner
            event's legs come from ONE snapshot (``phase`` and ``phase_bounds``,
            taken together under the buffer lock), whole event or none. A leg
            with no frozen bound, or whose buffered value is not its input
            mark's, holds its whole event out; a known prop never joins (it
            cannot move the headline). Nor does any leg of a market this run
            saw settle (`prices.settled_market_ids`).

            True only when the pre-hold read POSITIVELY found a stored row at
            or after a bound: the overlay cannot carry that event, only the
            ordinary write can. An unknown read (None) holds, as Polymarket's.
            """
            nonlocal queued_refresh
            legs_of = {}
            for oid in phase:
                event_id = cohort_event_ids.get(oid)
                if event_id is not None and oid not in non_blend_outcome_ids:
                    legs_of.setdefault(event_id, []).append(oid)
            quotes = {}
            for oids in legs_of.values():
                if all(
                    phase_bounds.get(oid) is not None
                    and getattr(batch_marks.get(oid), "probability", None) == phase[oid][0]
                    and market_id_by_outcome.get(oid) not in prices.settled_market_ids
                    for oid in oids
                ):
                    quotes.update({oid: (phase[oid][0], phase_bounds[oid]) for oid in oids})
            # Outside the buffer lock, as Polymarket's: one bounded read, NEW
            # quotes only, so a long hold costs no read per flush.
            if held_quotes.has_new_quotes(quotes):
                count_work()
            ambiguous = (
                await held_quotes.stored_at_or_after(get_task_session, quotes)
                if quotes else set()
            )
            async with buffer_lock:
                for oids in legs_of.values():
                    refused = bool(ambiguous) and not ambiguous.isdisjoint(oids)
                    if refused or any(
                        market_id_by_outcome.get(oid) in prices.settled_market_ids
                        for oid in oids
                    ):
                        # An older held quote must not outlive the newer input,
                        # nor a settlement that arrived during the read.
                        held_quotes.release(oids)
                        for oid in oids:
                            quotes.pop(oid, None)
                moved = event_ids_for_outcomes(cohort_event_ids, held_quotes.hold(quotes))
                primary_quote_custody.admitted(batch_primary_inputs, quotes)
            # A held quote can still owe its first stamp after the refresh
            # floor deferred it. Re-admit that debt even when the quote itself
            # is unchanged; otherwise the unfinished-price fence keeps it out
            # until the price-row lock releases. The refresher still owns its
            # floor and same-event exclusion. Only changed quotes are fresh;
            # unchanged pending quotes retain the ordinary debt budget.
            owed_held = moved | set(blend_refresher.pending_event_ids())
            held_ready = [oid for oid in quotes if cohort_event_ids.get(oid) in owed_held]
            if held_ready:
                # Its rows stay buffered and retried; its events may stamp now.
                unfinished_price_ids.difference_update(held_ready)
                newly_held = [oid for oid in held_ready if cohort_event_ids.get(oid) in moved]
                if newly_held:
                    queue_committed(index, phase, newly_held)
                else:
                    queued_refresh = True
                if prices.stamping is None or prices.stamping.done():
                    await stamp_done()
                    await stamp_start()
                else:
                    stamp_admit()
            return bool(ambiguous)

        def keep_queued():
            nonlocal queued_refresh
            blend_refresher.adopt_pending(queued_events)
            queued_events.clear()
            queued_marks.clear()
            queued_refresh = False

        try:
            for index, phase in enumerate(phases):
                # The owner has finished its phase and is joining this writer.
                # Finish only the in-flight whole event; untouched buffered
                # cohorts belong to a later flush, not to this owner's wait.
                if beside_stopping is not None and beside_stopping():
                    break
                if beside_failed:
                    # A non-lock failure beside the last phase: as any other,
                    # the unpaid tail stays buffered for the retry.
                    return False
                if not final_drain and any(
                    prices.lock_retry_until.get(oid, 0) > _mono() for oid in phase
                ):
                    # Keep the planner's whole group and unfinished-price fence.
                    # New ticks on the same game cannot bypass its held cohort.
                    #
                    # #10090: but the write's retry cooldown must not delay a
                    # NEWLY received quote (Root attempt21: Kalshi .395 waited
                    # out the 2 s cooldown behind a held .375). No UPDATE and no
                    # change to the retry deadline: the newest whole-event
                    # snapshot is offered to the overlay, which stamps only a
                    # changed quote, and only once the event's stamp is free.
                    if held_quotes is not None:
                        if prices.stamping is not None and prices.stamping.done():
                            await stamp_done()
                        if prices.held_events(blend_refresher).isdisjoint(
                            event_ids_for_outcomes(cohort_event_ids, phase)
                        ):
                            async with buffer_lock:
                                phase = {
                                    oid: price_buffer.get(oid, entry)
                                    for oid, entry in phase.items()
                                }
                                for oid in phase:
                                    if oid in input_marks:
                                        batch_marks[oid] = input_marks[oid]
                                    else:
                                        batch_marks.pop(oid, None)
                                batch_primary_inputs.update(primary_quote_custody.snapshot(phase))
                                phase_bounds = {
                                    oid: held_quotes.bound_for(batch_marks.get(oid))
                                    for oid in phase
                                }
                            await admit_held_phase(index, phase, phase_bounds)
                    continue
                # #10090: live games are first and never budget-deferred; past the
                # budget every later phase stays buffered for the next flush.
                if not final_drain and flush_budget_spent(
                    flush_started, phase, cohort_event_ids, live_event_ids,
                    flush_budget,
                ):
                    stats["budget_deferred"] += sum(len(p) for p in phases[index:])
                    break
                phase_live = bool(live_event_ids) and any(
                    cohort_event_ids.get(oid) in live_event_ids for oid in phase
                )
                if live_event_ids and not final_drain and not phase_live:
                    if live_preempts_tail(
                        flush_started, flush_period, nonlive_started, price_buffer,
                        batch, cohort_event_ids, live_event_ids,
                    ):
                        stats["live_preempted"] += sum(len(p) for p in phases[index:])
                        break
                    nonlive_started += 1
                if prices.stamping is not None and prices.stamping.done():
                    await stamp_done()
                    if queued_refresh:
                        await stamp_start()
                # Normally disjoint by the unchanged whole-event planner. A
                # late bridge may name an event in a later phase; implicit debt
                # captured by the active refresh must obey the same fence. So
                # must an event an earlier flush's refresh still holds.
                phase_events = event_ids_for_outcomes(cohort_event_ids, phase.keys())
                if not prices.stamping_events.isdisjoint(phase_events):
                    if final_drain:
                        await stamp_done()
                    elif not prices.held_events(blend_refresher).isdisjoint(
                        phase_events
                    ):
                        # #10090: that event's stamp is still queued or running.
                        # Joining waited for the WHOLE refresh and held every
                        # later phase and flush with it, independent games
                        # included. The whole cohort stays buffered at the head
                        # instead, like a lock retry; the next flush writes it
                        # once its stamp has returned. An event whose stamp has
                        # returned writes now and is admitted again.
                        stats["stamp_fenced"] += len(phase)
                        continue
                if beside is None and prices.beside_written:
                    # #10090 (Argon Rank 1) — ORDERING. A live write beside an
                    # earlier phase committed these outcomes' newest buffered
                    # value and took it out of the buffer. Re-reading below
                    # would fall back to this flush's OLDER snapshot and write
                    # it over that newer price. Dropped instead. (The beside
                    # writer for THIS phase excludes it, and the last one was
                    # joined before it began, so nothing moves them between
                    # here and the re-read.) A tick since is still buffered and
                    # is written; a settlement's removal keeps its fallback.
                    async with buffer_lock:
                        superseded = {
                            oid for oid in phase
                            if oid in prices.beside_written and oid not in price_buffer
                        }
                    if superseded:
                        stats["beside_superseded"] = (
                            stats.get("beside_superseded", 0) + len(superseded)
                        )
                        unfinished_price_ids.difference_update(superseded)
                        phase = {
                            oid: entry for oid, entry in phase.items()
                            if oid not in superseded
                        }
                        if not phase:
                            continue
                # The overlay carries a refused probe's quotes to the stamp;
                # an ambiguity episode, any earlier refusal and the beside
                # pass (C1: its refusal would skip the next main start) take
                # the budget.
                short_live_probe = (
                    phase_live and not final_drain and held_quotes is not None
                    and flush_started is not None and beside is None
                    and not any(oid in prices.ambiguous_retry_since for oid in phase)
                    and prices.short_probe_refused.isdisjoint(phase)
                )
                declined = 0
                phase_bounds = {}
                # #10090: units a row lock elsewhere held back of this phase.
                skipped_phase = {}
                held_ambiguous = False
                written_outcome_ids: list[int] = []
                # #10090 the preview graph cache: the rows the UPDATE returned,
                # handed to the refresher only once this phase has committed.
                returned_rows: list = []
                # #11929: this phase's chart points, written in its transaction.
                history_plan = None
                written_observations: dict = {}
                primary_observations: dict = {}
                phase_clock = None
                clock_ticket = (
                    held_quotes.begin_write_clock()
                    if held_quotes is not None and not final_drain else None
                )
                in_flight_ids.clear()
                in_flight_ids.update(phase)
                if (
                    beside is None and live_event_ids and not final_drain
                ):
                    beside_task = asyncio.create_task(serve_live_beside())
                try:
                    count_work()
                    async with (
                        prices.waited("db", rows=len(phase), live=phase_live),
                        get_task_session() as session,
                    ):
                        # #10661: bound each lock acquisition in this transaction.
                        # Pool checkout and total phase duration have separate costs.
                        if not final_drain:
                            async with prices.waited("set_lock"):
                                await session.execute(
                                    SET_LOCK_TIMEOUT_SQL,
                                    {"ms": lock_timeout_value(
                                        SHORT_PROBE_LOCK_TIMEOUT_MS if short_live_probe
                                        else PRICE_PHASE_LOCK_TIMEOUT_MS
                                    )},
                                )
                        # The admitted whole-question phase keeps its IDs and
                        # ordering, but takes the newest eligible tuple and its
                        # matching receipt before writing. A concurrent open-leg
                        # settlement may remove an ID; retain its admitted tuple
                        # for the existing authoritative SQL refusal to judge.
                        async with buffer_lock:
                            phase = {
                                oid: price_buffer.get(oid, entry)
                                for oid, entry in phase.items()
                            }
                            for oid in phase:
                                if oid in input_marks:
                                    batch_marks[oid] = input_marks[oid]
                                else:
                                    batch_marks.pop(oid, None)
                            batch_primary_inputs.update(primary_quote_custody.snapshot(phase))
                            # #11138: each input's frozen DB bound travels WITH
                            # this snapshot (lane1 B1), for a lock refusal below.
                            if held_quotes is not None:
                                phase_bounds = {
                                    oid: held_quotes.bound_for(batch_marks.get(oid))
                                    for oid in phase
                                }
                            preview_observations = (
                                getattr(blend_refresher, "preview_accepted_observations", None)
                                if not final_drain and getattr(blend_refresher, "preview_events", ()) else None
                            )
                            observation_tokens = (
                                {oid: observation_continuity.get(oid) for oid in phase}
                                if callable(preview_observations) else {}
                            )
                        # #10693: the phase's rows go through the run's price pipeline,
                        # in batch order. A run of two or more consecutive rows of one
                        # shape (full book / no book, `utils/kalshi_price_statement.py`)
                        # is ONE driver round trip on the supported SQLAlchemy/asyncpg
                        # pair; a single row, or any other installed pair, is the
                        # ordinary one execute per row. Either way each row runs the
                        # same statement with the same binds, the phase stays one
                        # transaction, and a lock timeout or any error raises here with
                        # the whole phase rolled back. Nothing submitted is replayed.
                        #
                        # The statement (built once per process, #10689) carries:
                        #
                        # #8753: the book columns move only when the tick carried BOTH
                        # sides; otherwise each is set to itself (a no-op). Half a book
                        # beside the other half from an older REST poll is a quote
                        # nobody ever offered.
                        #
                        # #9484: the TABLE, not the entity. An ORM-enabled UPDATE ...
                        # RETURNING comes back as an ORM result with no `rowcount`;
                        # the Core form returns the rows that actually took the price.
                        #
                        # #5411 — A SETTLED CONTRACT HAS NO LIVE PRICE. It is worth
                        # exactly 1 or 0, and #5246 made every reachable settlement
                        # writer say so. This socket had never heard of settlement: it
                        # wrote `current_probability` unconditionally, so 189 of the
                        # 6,895 rows that repair cleared were re-priced within 55
                        # minutes (one burst, 22:48-22:52Z on 9/11) and eliminated
                        # players went back to showing a live number. The invariant
                        # was enforced on ENTRY and not on UPDATE.
                        #
                        # The refusal is the TIER-3 set, not `IS NOT NULL`, and the
                        # distinction is the whole correctness of it: the two live US
                        # Open finalists carry `ungradeable_result` (tier 1 — a
                        # RETRACTION meaning the venue never called it, explicitly
                        # reversible by evidence), so refusing every graded-looking
                        # row would have FROZEN the two rows that most need to move.
                        # Guess-family and NULL rows stay writable for the same
                        # reason. `or_` with an explicit NULL arm because the column
                        # is nullable and `NOT IN (...)` is NULL — not TRUE — for a
                        # NULL source. Mirrors `polymarket_ws`'s `is_authoritative`
                        # skip; that socket has always had this guard.
                        #
                        # This socket IS a live writer of this row, so it owes both
                        # stamps the polls owe (#2024). Without `last_updated` the
                        # playoff grid's liveness gate read actively-streaming rows as
                        # days stale — measured 2026-08-30 at up to 23 days on rows
                        # whose price had moved seconds earlier.
                        #
                        # #10090 — A HELD LEG'S LANDING WRITE ALWAYS WRITES. The
                        # stamp already carries its held quote, with a basis later
                        # than the row's `last_updated`. If the newest input has
                        # returned to the value the row still stores (.395 →
                        # held .375 → .395), the repeat predicate declines it,
                        # nothing is returned, no refresh is owed, and a stamp
                        # built from the row would be refused anyway. The page
                        # kept .375 (Root attempt30, exact PR #11190 tree). The
                        # forced write re-stamps `last_updated` past that basis
                        # and returns the row. Held legs only: every other row
                        # keeps the repeat predicate.
                        held_ids = (
                            () if held_quotes is None
                            else {oid for oid in phase if oid in held_quotes}
                        )
                        # #10090 — ONE LOCKED ROW HOLDS ONLY ITS OWN UNIT. A row
                        # another transaction held refused the whole phase (up
                        # to 200 updates) until it let go (v5973: 3.3 min). The
                        # rows are now locked SKIP LOCKED first: a skipped row
                        # holds back its event (a speaking leg; no event is
                        # written half) or its market, and the rest of the
                        # phase writes and commits now. Held back is exactly
                        # a refused phase: buffered, unfinished, offered to the
                        # overlay below. One unit already holds back only
                        # itself and keeps today's wait; the final drain waits.
                        def write_unit(oid):
                            event_id = cohort_event_ids.get(oid)
                            if event_id is not None and oid not in non_blend_outcome_ids:
                                return ("event", event_id)
                            return ("market", market_id_by_outcome.get(oid, -oid))

                        skip_locked = getattr(prices, "skip_locked", None)
                        # Row locks (and SKIP LOCKED) are PostgreSQL's.
                        bind = getattr(session, "bind", None)
                        if (not final_drain and callable(skip_locked)
                                and getattr(getattr(bind, "dialect", None), "name", None) == "postgresql"
                                and len({write_unit(oid) for oid in phase}) > 1):
                            locked_out = await skip_locked(
                                session, phase,
                                forced_ids=set(held_ids) | (set(phase) & primary_quote_custody.pending(batch_primary_inputs)),
                            )
                            if locked_out:
                                # Its market too: no question is written half.
                                held_units = {write_unit(oid) for oid in locked_out} | {
                                    ("market", market_id_by_outcome.get(oid, -oid))
                                    for oid in locked_out
                                }
                                skipped_phase = {
                                    oid: entry for oid, entry in phase.items()
                                    if write_unit(oid) in held_units
                                    or ("market", market_id_by_outcome.get(oid, -oid)) in held_units
                                }
                                phase = {
                                    oid: entry for oid, entry in phase.items()
                                    if oid not in skipped_phase
                                }
                        async with contextlib.aclosing(
                            prices.phase(
                                session, phase, force_observation=final_drain,
                                forced_ids=set(held_ids) | (set(phase) & primary_quote_custody.pending(batch_primary_inputs)),
                            )
                        ) as price_results:
                            async for result in price_results:
                                # #5411 — a settled row matches the id and fails the
                                # guard, so it returns no row. A fresh repeat can
                                # also return nothing. Only returned rows are writes;
                                # no local observation time substitutes for them.
                                declined += result.attempted - result.rowcount
                                # #9484: one market invalidation per row the UPDATE
                                # RETURNED, stamped with the stored `last_updated` —
                                # never the buffered id, never a local clock. A #5411
                                # refusal or a deleted row returns nothing, so it
                                # signals nothing. Staged against this transaction;
                                # published below only once the outer commit landed.
                                #
                                # And only when the write changed what a reader is
                                # served (price or book, `quote_moved_column`). A tick
                                # that only re-stamped `last_updated` (volume, open
                                # interest, a due liveness refresh) still writes —
                                # liveness reads that stamp — but a frame for it sends
                                # every held page to re-read an unchanged row (ux,
                                # #9526).
                                for row in result.all():
                                    written_outcome_ids.append(row.id)
                                    returned_rows.append(row)
                                    returned_clock = getattr(row, "database_clock", None)
                                    if returned_clock is not None:
                                        phase_clock = (returned_clock if phase_clock is None
                                                       else max(phase_clock, returned_clock))
                                    primary_observations[row.id] = row.last_updated
                                    if exact_trace is not None:
                                        with contextlib.suppress(Exception):
                                            if exact_trace.tracks(batch_marks.get(row.id)):
                                                written_observations[row.id] = row.last_updated
                                    if not row.quote_moved:
                                        stats["quotes_unchanged"] += 1
                                        continue
                                    queue_market_change(
                                        session,
                                        market_id=row.market_id,
                                        source="kalshi",
                                        outcome_observed_at={row.id: row.last_updated},
                                    )

                        # #6598 / CERT-3182. `rank` is derived from the price this loop
                        # just moved, and nothing in this module has ever written it —
                        # so a favourite changing hands mid-game left the board numbered
                        # by whichever REST poll last saw it, on the exact rows this
                        # socket exists to keep current.
                        #
                        # KEYED ON THE ROWS THAT ACTUALLY WROTE, not on the batch: a
                        # settled row declined by the #5411 guard changed nothing, and
                        # re-deriving its market's field would be this socket reaching a
                        # board it was just refused. Same session, so it lands in the
                        # transaction that carries the prices.
                        reranked_markets = {
                            market_id_by_outcome[oid]
                            for oid in written_outcome_ids
                            if oid in market_id_by_outcome
                        }
                        rerank_skipped_markets: set[int] = set()
                        if reranked_markets:
                            async with prices.waited("rerank"):
                                use_skip_locked = (
                                    not final_drain
                                    and getattr(getattr(bind, "dialect", None), "name", None) == "postgresql"
                                    and getattr(rerank_market_fields_stmt, "_supports_skip_locked", False)
                                )
                                if use_skip_locked:
                                    from app.utils.futures_rank import execute_rerank_with_tracking

                                    updated_cnt, rerank_skipped_markets = await execute_rerank_with_tracking(
                                        session,
                                        sorted(reranked_markets),
                                        skip_locked=True,
                                    )
                                    stats["ranks_rederived"] += updated_cnt
                                else:
                                    stats["ranks_rederived"] += (
                                        await session.execute(
                                            rerank_market_fields_stmt(sorted(reranked_markets))
                                        )
                                    ).rowcount
                        # #11929 — bounded chart history from the committed
                        # write: the rows this UPDATE returned, at the values
                        # it wrote, one INSERT in this same transaction. Never
                        # from a preview; memory advances only after COMMIT.
                        history = getattr(prices, "stream_history", None)
                        if getattr(history, "enabled", False) is True and returned_rows:
                            history_plan = history.plan(returned_rows, phase)
                            await history.write(session, history_plan)
                    if not flush_counted and beside is None:
                        stats["flushes"] += 1
                        flush_counted = True
                    stats["price_updates"] += len(phase) - declined
                    if beside is not None:
                        stats["live_beside"] = (
                            stats.get("live_beside", 0) + len(written_outcome_ids)
                        )
                    # First observations are forced, so their missing rows still
                    # mean settled/deleted. Repeats may also be skipped by SQL.
                    first_declined = sum(
                        oid not in prices.committed_outcome_ids
                        and oid not in written_outcome_ids
                        for oid in phase
                    )
                    stats["settled_declined"] += first_declined
                    if declined > first_declined:
                        stats["repeat_or_settled_declined"] = (
                            stats.get("repeat_or_settled_declined", 0)
                            + declined
                            - first_declined
                        )
                    stats["open_contract_prices_written"] += sum(
                        1 for oid in written_outcome_ids
                        if oid in open_contract_outcome_ids
                    )
                except Exception as exc:
                    in_flight_ids.clear()  # rolled back: nothing of it landed
                    await end_beside()
                    # Q491 — the batch is still in `price_buffer`, so the next flush
                    # retries it. Before Q491 the buffer was drained up front and a
                    # failed write discarded those prices outright: the socket only
                    # refills an outcome when that market ticks again, and 86.7% of open
                    # Polymarket markets never tick, so one transient error left the
                    # card on its old number with a stale `last_updated` (#2024).
                    #
                    # #10661: a lock timeout retains this component but permits later
                    # independent components. Other errors still stop the unpaid tail.
                    lock_timed_out = is_lock_timeout(exc)
                    unpaid = (
                        len(phase) if lock_timed_out
                        else sum(len(p) for p in phases[index:])
                    )
                    probe_refused = short_live_probe and lock_timed_out
                    if probe_refused:
                        # #10090: the short probe's expected answer under a
                        # row lock. Not a failed write: the phase is retried at
                        # the ordinary budget below, and only that retry's
                        # refusal is an error.
                        stats["short_probe_refused"] += len(phase)
                        prices.short_probe_refused.update(phase)
                    else:
                        stats["errors"] += 1
                        stats["requeued"] += unpaid
                    if exact_trace is not None:
                        with contextlib.suppress(Exception):
                            exact_trace.write_failed(
                                [batch_marks[oid] for oid in phase if oid in batch_marks],
                                "LOCK_TIMEOUT" if lock_timed_out else "ROLLED_BACK",
                            )
                    if probe_refused:
                        logger.debug(
                            "Kalshi WS: short probe refused (%d updates retried "
                            "at the ordinary lock budget)", unpaid,
                        )
                    else:
                        logger.exception(
                            "Kalshi WS: flush error (%d updates retained for retry)", unpaid
                        )
                    if lock_timed_out:
                        if not final_drain and held_quotes is not None:
                            # #10090: the received quotes reach the stamp now.
                            held_ambiguous = await admit_held_phase(index, phase, phase_bounds)
                            if short_live_probe and held_ambiguous:
                                # Preserve this episode even if an admitted sibling
                                # stamp fences the inserted attempt until next flush.
                                if flush_started is not None:
                                    since = min(
                                        prices.ambiguous_retry_since.get(oid, flush_started)
                                        for oid in phase
                                    )
                                    prices.ambiguous_retry_since.update(dict.fromkeys(phase, since))
                                # Overlay refused: give this same whole phase
                                # its ordinary 50 ms attempt before moving on.
                                # Re-enter the original fencing and snapshot
                                # path; no row is removed on the failed probe.
                                # Inserting at index + 1 while enumerating
                                # `phases` is deliberate: the loop reaches it
                                # next, and `short_probe_refused` makes it the
                                # ordinary budget, so it cannot re-insert.
                                phases.insert(index + 1, phase)
                                continue
                            # For FUTURE inputs, never to re-date this batch.
                            await held_quotes.sample_database_clock(get_task_session)
                        # The transaction rolled back; all its prices remain buffered.
                        # Only proceed to phases the unchanged planner separated.
                        had_lock_failure = True
                        if not final_drain:
                            until = _mono() + PRICE_FLUSH_SECONDS
                            # #10090: a KNOWN newer stored row refused the overlay,
                            # so only this write can deliver the live quote. Retry it
                            # at the next flush START, the cadence's own start-to-start
                            # clock (Root attempt24, 80 ms real lock: 2299.94 ms with
                            # the 2 s backoff, 530.55 ms counting from the failure,
                            # 278.29 ms from the flush start). For one window per
                            # write, then the ordinary backoff: a sustained hold
                            # costs at most PRICE_FLUSH_SECONDS / flush_period extra
                            # 50 ms attempts, never a 4 Hz stream. Unknown reads,
                            # non-live phases and every other failure keep 2 s.
                            if held_ambiguous and phase_live and flush_started is not None:
                                since = min(
                                    prices.ambiguous_retry_since.get(oid, flush_started)
                                    for oid in phase
                                )
                                prices.ambiguous_retry_since.update(dict.fromkeys(phase, since))
                                if flush_started - since < PRICE_FLUSH_SECONDS:
                                    until = flush_started + flush_period
                            elif probe_refused:
                                # #10090: the overlay carries the quotes to the
                                # stamp, but the row, its chart point and REST
                                # readers wait for this write: its ordinary-budget
                                # attempt is at the next flush start, not 2 s on.
                                until = flush_started + flush_period
                            prices.lock_retry_until.update(dict.fromkeys(phase, until))
                        continue
                    return False

                # #11929: the phase's transaction committed; its chart points
                # are stored, so their legs' memory advances now.
                if history_plan is not None:
                    prices.stream_history.committed(history_plan)
                if skipped_phase:
                    # #10090: counted, never logged per flush. Still buffered
                    # and unfinished; no cooldown, so the next flush retries it
                    # without holding the rest of its next phase.
                    stats["price_rows_skipped_locked"] = (
                        stats.get("price_rows_skipped_locked", 0) + len(skipped_phase)
                    )
                    if exact_trace is not None:
                        with contextlib.suppress(Exception):
                            exact_trace.write_failed(
                                [batch_marks[oid] for oid in skipped_phase if oid in batch_marks],
                                "LOCK_SKIPPED",
                            )
                    if not phase:
                        # Nothing of it committed: exactly a refused phase.
                        in_flight_ids.clear()
                        await end_beside()
                        if not final_drain and held_quotes is not None:
                            await admit_held_phase(index, skipped_phase, phase_bounds)
                        continue
                if held_quotes is not None:
                    # Landed (or refused as settled/missing): the row is the truth.
                    held_quotes.release(phase)
                # The transaction has committed. Register debt before any
                # publication/bookkeeping await can be interrupted.
                # #10090 `price_commit_ack_wall`, the PM parity column: the
                # phase's frozen marks for the rows it returned.
                from app.tasks.live_blend_refresh import (
                    _wall, note_price_commit_ack, price_commit_ack_log_on,
                )

                if written_outcome_ids and price_commit_ack_log_on():
                    note_price_commit_ack(
                        tail_receipts,
                        [batch_marks.get(oid) for oid in written_outcome_ids],
                        _wall(),
                    )
                prices.committed_outcome_ids.update(written_outcome_ids)
                primary_quote_custody.committed(batch_primary_inputs, primary_observations)
                for oid in phase:
                    prices.lock_retry_until.pop(oid, None)
                    prices.ambiguous_retry_since.pop(oid, None)
                    prices.short_probe_refused.discard(oid)
                unfinished_price_ids.difference_update(phase)
                in_flight_ids.clear()
                committed_price_ids.update(phase)
                if beside is not None:
                    prices.beside_written.update(phase)
                registered = queue_committed(index, phase, written_outcome_ids)
                note_committed = getattr(blend_refresher, "note_committed_rows", None)
                if returned_rows and not final_drain and callable(note_committed):
                    # Before any await: the committed rows' own preview may go
                    # out ahead of the stamp's read (`note_committed_rows`).
                    note_committed(returned_rows, marks=batch_marks)
                # The enclosing session exited normally: publish its returned
                # DB time before another await, never before COMMIT or on failure.
                price_clock_ready = (
                    held_quotes.publish_write_clock(clock_ticket, phase_clock)
                    if clock_ticket is not None else False
                )

                if exact_trace is not None:
                    with contextlib.suppress(Exception):
                        for oid, observed_at in written_observations.items():
                            exact_trace.committed(batch_marks.get(oid), observed_at)
                        exact_trace.write_failed(
                            [batch_marks[oid] for oid in phase
                             if oid not in written_outcome_ids and oid in batch_marks],
                            "NO_WRITE_UNCHANGED_SETTLED_OR_MISSING",
                        )

                # Debt is registered: now join anything written beside it.
                await end_beside()

                clock_after_delivery = (
                    bool(written_outcome_ids) and not final_drain
                    and held_quotes is not None and not price_clock_ready
                )
                if (not final_drain and held_quotes is not None
                        and not clock_after_delivery and not price_clock_ready):
                    # A committed write advanced last_updated: sample AFTER it,
                    # for future inputs only.
                    await held_quotes.sample_database_clock(get_task_session)
                if callable(preview_observations):
                    observation_groups = {}
                    written_events = event_ids_for_outcomes(cohort_event_ids, written_outcome_ids)
                    for oid, (value, _bid, _ask) in phase.items():
                        eid = cohort_event_ids.get(oid)
                        if eid in blend_refresher.preview_events and eid not in written_events:
                            observation_groups.setdefault(eid, {})[oid] = (
                                value, phase_bounds.get(oid), batch_marks.get(oid),
                            )
                    window = getattr(blend_refresher, "_admission", None)
                    releases = {eid: window.released.get(eid, 0) if window else 0
                                for eid in observation_groups}

                    async def validate_observations(event_ids):
                        async with buffer_lock:
                            held = (prices.held_events(blend_refresher)
                                    if prices.stamping is not None and not prices.stamping.done() else set())
                            current_window = getattr(blend_refresher, "_admission", None)
                            if held is None or (current_window is not None and current_window is not window):
                                return set()
                            allowed = set()
                            for eid in event_ids:
                                if eid in held or (window and window.released.get(eid, 0) != releases[eid]):
                                    continue
                                valid = True
                                for oid, (value, bound, mark) in observation_groups[eid].items():
                                    token = observation_tokens.get(oid)
                                    latest = input_marks.get(oid)
                                    if (token is None or observation_continuity.get(oid) != token
                                            or observation_signature(token[2]) != token[3]
                                            or cohort_event_ids.get(oid) != eid
                                            or market_id_by_outcome.get(oid) in prices.settled_market_ids
                                            or oid in non_blend_outcome_ids
                                            or mark is None or latest is None or bound is None
                                            or getattr(mark, "probability", None) != value
                                            or getattr(latest, "probability", None) != value
                                            or getattr(latest, "seq", -1) < getattr(mark, "seq", 0)):
                                        valid = False
                                        break
                                if valid:
                                    allowed.add(eid)
                            return allowed

                    if observation_groups:
                        # Preserve recovery before potentially blocked unrelated
                        # observation work; its input bounds remain frozen.
                        if clock_after_delivery:
                            await held_quotes.sample_database_clock(get_task_session)
                            clock_after_delivery = False
                        await preview_observations(observation_groups, validate_observations)
                # The event refresh uses its own session and committed prices.
                # Start it before awaiting the separate MARKET notification;
                # either delivery can progress while the other awaits Redis.
                if prices.stamping is None or prices.stamping.done():
                    await stamp_done()
                    if queued_refresh:
                        await stamp_start()
                elif queued_refresh:
                    stamp_admit()

                if clock_after_delivery:
                    # The committed cohort can start display work now. This
                    # sample only bounds FUTURE inputs and still completes
                    # before the next price phase starts.
                    await held_quotes.sample_database_clock(get_task_session)

                # #9484: keep every committed MARKET notification, including
                # standalone futures/props which have no event blend.
                async with prices.waited("publish"):
                    await blend_refresher.publish_market_changes(session)

                # Q491 repair 2 — the write landed, so and only so do these entries
                # leave the buffer. The `== prob` test is what used to be `setdefault`:
                # `handle_ticker` may have buffered a FRESHER price for the same outcome
                # while this write was in flight, and that newer value is the truth, so
                # it must survive to the next flush rather than be dropped as "already
                # written". Same contract, enforced at removal instead of at re-queue.
                async with buffer_lock:
                    for outcome_id, entry in phase.items():
                        if (price_buffer.get(outcome_id) == entry
                                and primary_quote_custody.received.get(outcome_id) == batch_primary_inputs.get(outcome_id)):
                            del price_buffer[outcome_id]
                    if reranked_markets:
                        prices.pending_rerank_markets.difference_update(
                            reranked_markets - rerank_skipped_markets
                        )
                        prices.pending_rerank_markets.update(rerank_skipped_markets)
                    if live_event_ids and not final_drain:
                        yield_written_nonlive_tail(
                            price_buffer, phase, written_outcome_ids,
                            cohort_event_ids, live_event_ids, final_drain,
                        )

                # Admission may fill an unknown bridge during the postcommit
                # awaits. Recheck at the original trigger boundary as well.
                queue_committed(index, phase, written_outcome_ids, registered=registered)
                # Only newly admitted bridge events need another launch. Known
                # events were already registered before MARKET publication.
                if prices.stamping is None or prices.stamping.done():
                    await stamp_done()
                    if queued_refresh:
                        await stamp_start()
                elif queued_refresh:
                    stamp_admit()
                if skipped_phase and not final_drain and held_quotes is not None:
                    # #10090: the held-back units' received quotes reach the
                    # stamp now, as a refused phase's do (`admit_held_phase`).
                    await admit_held_phase(index, skipped_phase, phase_bounds)
            if beside_failed:
                return False
            # Lock retries are bounded on their cohorts above. A handled lock
            # must not add two seconds after unrelated successful work.
            return not had_lock_failure if final_drain else True
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if cancelled:
                try:
                    await end_beside(cancel=True)
                    await stamp_done(cancel=True)
                finally:
                    keep_queued()
            else:
                try:
                    await end_beside()
                    # #10090: the refresh is the run's; this flush returns
                    # without waiting for it, so the next flush's committed
                    # cohort joins it rather than waiting behind an unrelated
                    # older stamp. The consumer joins it at a scope change and
                    # before its final drain.
                    if prices.stamping is not None and prices.stamping.done():
                        await stamp_done()
                    if queued_refresh and prices.stamping is not None:
                        stamp_admit()
                        if queued_refresh and not queued_events:
                            # Only prior debt: it stays owed for a later flush,
                            # which never waits on the running refresh for it.
                            queued_marks.clear()
                            queued_refresh = False
                    if queued_refresh:
                        # Refused: the same event is still held, or the running
                        # call no longer admits. Join it, as before, then start.
                        await stamp_done()
                        await stamp_start()
                    if final_drain:
                        # The drain has no next flush: its hand-off and exit
                        # follow, so no stamp may outlive it.
                        await stamp_done()
                except asyncio.CancelledError:
                    # Cancellation landing on the final/error join has the same
                    # precedence and debt preservation as one during a write.
                    try:
                        await stamp_done(cancel=True)
                    finally:
                        keep_queued()
                    raise

    async def drain_prices():
        """The LAST flush of this consumer's life — retry, never requeue.

        Q491 repair (CERT-654 BLOCK). `flush_prices` hands a failed batch back to
        `price_buffer` so the next periodic flush retries it. At recycle and at
        shutdown there IS no next flush, so that requeue is a silent drop — the
        certifier's exact-head probe read `writes=[]`, `errors=1`, `requeued=1`.
        Here we call `flush_prices` again instead, up to `FINAL_FLUSH_ATTEMPTS`,
        each attempt on a fresh session.

        Every attempt after the first is counted, so a dyno that routinely needs
        them is visible rather than merely quiet.

        #10661: without the periodic per-phase lock timeout. Three immediate
        attempts at 500 ms each would drop a price whose row is held ~1.5 s;
        waiting for the lock is what lets that price commit.
        """
        try:
            for attempt in range(FINAL_FLUSH_ATTEMPTS):
                await flush_prices(final_drain=True)
                async with buffer_lock:
                    if not price_buffer and not prices.ask_ceilings and not prices.pending_rerank_markets:
                        return
                if attempt + 1 < FINAL_FLUSH_ATTEMPTS:
                    stats["final_flush_retries"] += 1
        except asyncio.CancelledError:
            # Q491 repair 2: a hard cancel during the LAST drain. The
            # cancellation must keep travelling (CERT-491 — swallowing it makes
            # the runner relaunch a consumer the process is stopping), but the
            # prices it strands must be REPORTED on the way out rather than
            # vanishing at the silent `errors=0, requeued=0` CERT-659 measured.
            stranded = (
                len(price_buffer)
                + len(prices.ask_ceilings)
                + len(prices.pending_rerank_markets)
            )
            if stranded:
                stats["final_flush_dropped"] += stranded
                logger.error(
                    "Kalshi WS: %d price updates STRANDED by cancellation "
                    "during the final drain — these are lost, not deferred",
                    stranded,
                )
            raise
        async with buffer_lock:
            stranded = (
                len(price_buffer)
                + len(prices.ask_ceilings)
                + len(prices.pending_rerank_markets)
            )
        if stranded:
            # Loud: this is the one place a price genuinely cannot be retried
            # again, so it must never be inferable only from a silence.
            stats["final_flush_dropped"] += stranded
            logger.error(
                "Kalshi WS: %d price updates STRANDED after %d final-flush "
                "attempts — these are lost, not deferred",
                stranded, FINAL_FLUSH_ATTEMPTS,
            )

    async def join_flush_then_drain():
        """#10090 review: the cancelled periodic flush — and the stamp it joins
        on the way out — finishes before the final drain enters the refresher,
        so two refreshes never share its throttle/retry sets and receipts.

        Joined to COMPLETION, never to a timeout (Root 1648Z): a flush whose
        rollback outlasts the reap bound is still inside the refresher, so
        draining then would be the overlap this exists to prevent. Its own
        DB/socket bounds end it, and `loops_stop` ends a flush that lost its
        cancellation at its next turn. A second cancellation landing on the
        join is recorded, not obeyed early: the join and the drain both still
        run, then the cancellation propagates.

        #10090: a refresh an earlier flush started may still be running after
        the flush loop has stopped. It is joined to completion here too, so
        its committed stamps finish and nothing shares the refresher with the
        drain.
        """
        interrupted = None
        while not flush_task.done():
            try:
                await asyncio.wait({flush_task}, timeout=LOOP_REAP_TIMEOUT_S)
            except asyncio.CancelledError as exc:
                interrupted = exc
                continue
            if not flush_task.done():
                logger.error(
                    "Kalshi WS: cancelled flush still running after %.0fs; "
                    "the final drain waits for it",
                    LOOP_REAP_TIMEOUT_S,
                )
        try:
            await prices.join_stamp(blend_refresher)
        except asyncio.CancelledError as exc:
            # Joined before re-raising; the drain still runs first.
            interrupted = exc
        try:
            await drain_prices()
        finally:
            if interrupted is not None:
                raise interrupted

    def _parse_dollar(val) -> float | None:
        if val is None or val == "":
            return None
        try:
            return float(val)
        except (ValueError, TypeError):
            return None

    # #10090 — the one client whose frames may write each mapped ticker. A
    # replacement takes a shared ticker over at its first frame for it: it is
    # subscribed by then, so anything its predecessor still has unread is older
    # or also on the successor's ordered stream. One writer per ticker at every
    # instant, so an overlap never interleaves two streams into the buffer.
    ticker_owner: dict[str, _KalshiClient] = {}

    def lifecycle_admitted(client, msg) -> bool:
        """#10090 — True when ``client``'s lifecycle frame should be handled.

        A frame for a ticker another client owns is that client's, except
        between a replacement and its predecessor, which both deliver every
        shared settlement: there the first to run it handles it, once.
        """
        if client is None:
            return True
        ticker = (msg.get("market_ticker") or "").upper()
        owner = ticker_owner.get(ticker)
        if owner is not None and owner is not client and owner is not client.pair:
            return False
        seen = client.lifecycle_seen
        if seen is not None:
            key = (ticker, msg.get("status"), msg.get("event_type"), msg.get("result"))
            if key in seen:
                return False
            seen.add(key)
        return True

    async def handle_ticker(msg: dict, client=None):
        from app.utils.kalshi_empty_book import ask_with_zero_bid

        exact_trace = getattr(tail_receipts, "exact_trace", None)
        ticker = (msg.get("market_ticker") or msg.get("ticker", "")).upper()
        if client is not None:
            owner = ticker_owner.get(ticker)
            if owner is not None and owner is not client:
                if owner is client.predecessor and ticker in client.tickers:
                    ticker_owner[ticker] = client
                else:
                    if exact_trace is not None:
                        with contextlib.suppress(Exception):
                            exact_trace.decided(msg, reason="SUPERSEDED_CONNECTION")
                    return
        ids = ticker_to_ids.get(ticker) or open_contract_ids.get(ticker)
        if not ids:
            if exact_trace is not None:
                with contextlib.suppress(Exception):
                    exact_trace.decided(msg, reason="UNMAPPED")
            return

        market_id, outcome_id = ids
        # #10090 — a message for this game's contract, before the price policy.
        with contextlib.suppress(Exception):
            tail_receipts.note_raw(event_id_by_outcome.get(outcome_id))

        last_price = _parse_dollar(msg.get("price_dollars"))
        yes_bid = _parse_dollar(msg.get("yes_bid_dollars"))
        yes_ask = _parse_dollar(msg.get("yes_ask_dollars"))

        # #8753 — THE REST WRITER'S RULE, CALLED, NEVER RE-SPELLED. This used to
        # store the last trade whenever there was one, so a trade the live book
        # had already moved past became the stored price between polls: on
        # `/events/15315945` (Northwestern @ Indiana, live) the socket stored
        # Indiana "scores first TD" at 0.96 above its own 0.95 ask, and the
        # three exclusive legs of that card summed to 139%. The poll that wrote
        # the same row two minutes earlier would have stored the 0.77 midpoint;
        # the socket, being faster, won every time. One price policy per venue:
        # tight book → midpoint, else a trade the book does not refute. An ask
        # without that trade evidence supplies only a ceiling.
        prob = _kalshi_yes_probability(yes_bid, yes_ask, last_price)
        if (globals().get("KALSHI_WS_GAME_LAST_TRADE", False) and prob is not None
                and ticker in ticker_to_ids and _is_team_game_ticker(ticker)
                and last_price is not None
                and yes_bid is not None and yes_ask is not None
                and 0 < yes_bid < last_price < yes_ask < 1):
            # #10090 (Alex 11/01 ~12:25 PM PT, watching Jets-Raiders in the
            # Kalshi app, "moving constantly"): on a game's contracts the price
            # is the last trade while it sits inside the live book, as Kalshi
            # shows it and as a Polymarket trade already prices its leg. A
            # trade the book has moved past is still refused (#8753's rule).
            #
            # STRICTLY inside (Alex 11/01 3:57 PM PT, "they happen with such
            # regularity that I doubt they represent accuracy"): a trade AT the
            # bid or the ask is the bid-ask bounce. On a one-cent book the last
            # trade alternates 35/36 while the book never moves, and the chart
            # drew a spike every minute (Dolphins-Patriots 11/01: Kalshi's
            # stamps flipped 0.35/0.36 every ~20 s). Those keep the midpoint.
            prob = last_price
        ask_ceiling = ask_with_zero_bid(yes_bid, yes_ask) if prob is None else None
        if ask_ceiling is not None and market_id not in prices.settled_market_ids:
            async with buffer_lock:
                price_buffer.pop(outcome_id, None)
                input_marks.pop(outcome_id, None)
                primary_quote_custody.receive(outcome_id, {})
                prices.ask_ceilings[outcome_id] = (market_id, ticker, ask_ceiling)
                preview = getattr(blend_refresher, "market_preview", None)
                if preview is not None:
                    preview.forget((outcome_id,))
                held = getattr(blend_refresher, "held_quotes", None)
                if held is not None:
                    held.release((outcome_id,))
                if getattr(blend_refresher, "preview_events", ()):
                    note_observation_continuity(outcome_id, ticker, None)
                flush_wake.set()
            if exact_trace is not None:
                with contextlib.suppress(Exception):
                    exact_trace.decided(
                        msg, reason="ASK_CEILING", market=market_id, outcome=outcome_id,
                        event=event_id_by_outcome.get(outcome_id), probability=None,
                    )
            return
        # The socket's historical open bounds, kept: a terminal 0 or 1 is
        # settlement's to write (`handle_lifecycle`), never a streamed tick's.
        if prob is None or not 0 < prob < 1:
            if getattr(blend_refresher, "preview_events", ()):
                note_observation_continuity(outcome_id, ticker, None)
            if exact_trace is not None:
                with contextlib.suppress(Exception):
                    exact_trace.decided(
                        msg, reason=("MISSING_OR_INVALID_DOLLAR_FIELDS"
                                     if last_price is None and yes_bid is None and yes_ask is None
                                     else "PRICE_POLICY_REFUSED" if prob is None else "TERMINAL_OR_INVALID"),
                        market=market_id, outcome=outcome_id,
                        event=event_id_by_outcome.get(outcome_id), probability=prob,
                    )
            return

        async with buffer_lock:
            prices.ask_ceilings.pop(outcome_id, None)
            primary_quote_custody.receive(outcome_id, msg)
            price_buffer[outcome_id] = (prob, yes_bid, yes_ask)
            # #10090: the buffered price, to a held market's readers now (no I/O
            # here; one drain task publishes). Linked and open contracts alike.
            preview = getattr(blend_refresher, "market_preview", None)
            if preview is not None:
                preview.note(market_id, outcome_id, prob)
            if getattr(blend_refresher, "preview_events", ()):
                note_observation_continuity(outcome_id, ticker, (prob, yes_bid, yes_ask))
            # Under the lock, so seq order is buffer order. Never raises into
            # the socket: a receipt is evidence about the price, not the price.
            try:
                mark = tail_receipts.note_input(
                    event_id_by_outcome.get(outcome_id), outcome_id, prob, "ticker",
                )
            except Exception:
                mark = None
            # #10090 decision J: a blend leg's input — a slate winner or a
            # BRIDGED open contract, both read by the event's blend (lane1 R1)
            # — judged for agreement with what this source published.
            # Bookkeeping only.
            confirmed = getattr(tail_receipts, "confirmed", None)
            if confirmed is not None and outcome_id not in non_blend_outcome_ids:
                with contextlib.suppress(Exception):
                    confirmed.note_mark(mark)
            if mark is not None:
                input_marks[outcome_id] = mark
                # #11138: freeze this input's DB-clock lower bound with it.
                held = getattr(blend_refresher, "held_quotes", None)
                if held is not None:
                    held.note_input(mark)
            # #10090: evidence that this linked winner leg is trading now.
            if ticker in ticker_to_ids and outcome_id not in non_blend_outcome_ids:
                event_id = event_id_by_outcome.get(outcome_id)
                if event_id is not None:
                    flush_wake.set()
                    now = time.monotonic()
                    previous = winner_quoted_at.get(event_id)
                    winner_quoted_at[event_id] = now
                    if event_id not in live_event_ids and (
                        previous is None
                        or now - previous > QUOTE_PRIORITY_EVIDENCE_SECONDS
                    ):
                        admission_wake.set()
            if exact_trace is not None:
                with contextlib.suppress(Exception):
                    exact_trace.decided(
                        msg, reason="ACCEPTED", market=market_id, outcome=outcome_id,
                        event=event_id_by_outcome.get(outcome_id), probability=prob, mark=mark,
                    )

    async def handle_book_observation(msg, client):
        ticker = (msg.get("market_ticker") or "").upper()
        ids = ticker_to_ids.get(ticker)
        if ids is None or ticker_owner.get(ticker) is not client:
            return
        market_id, oid = ids
        eid = event_id_by_outcome.get(oid)
        if (eid not in blend_refresher.preview_events or eid not in live_event_ids
                or oid in non_blend_outcome_ids or market_id in prices.settled_market_ids):
            return
        bid, ask = _parse_dollar(msg.get("yes_bid_dollars")), _parse_dollar(msg.get("yes_ask_dollars"))
        value = _kalshi_yes_probability(bid, ask, None)
        midpoint = client.sock.current_book_midpoint(ticker)
        # Re-observe only a current tight midpoint; no last-trade/ask fallback.
        if (value is None or not 0 < value < 1
                or midpoint is None or round(float(midpoint), 6) != round(value, 6)):
            return
        held = getattr(blend_refresher, "held_quotes", None)
        # Read-only freeze BEFORE the first await. Do not replace the bound of
        # a pending price input by calling held.note_input for display work.
        bound = getattr(held, "_database_bound", None)
        signature = observation_signature(ticker)
        async with buffer_lock:
            if (signature is None or observation_signature(ticker) != signature
                    or ticker_owner.get(ticker) is not client):
                return
            mark = tail_receipts.note_input(eid, oid, value, "book_observation", msg.get("ts_ms"))
            # A winner leg by the guard above: a re-observed price agrees or
            # not with the published one (#10090 decision J).
            confirmed = getattr(tail_receipts, "confirmed", None)
            if confirmed is not None:
                with contextlib.suppress(Exception):
                    confirmed.note_mark(mark)
            if mark is not None:
                book_observation_pending[oid] = (eid, value, bound, mark, ticker, signature)
                book_observation_wake.set()
                flush_wake.set()

    async def flush_book_observations():
        async with buffer_lock:
            if not book_observation_pending:
                return
            owned = (prices.held_events(blend_refresher)
                     if prices.stamping is not None and not prices.stamping.done() else set())
            if owned is None:
                return
            busy = owned | {event_id_by_outcome.get(oid) for oid in price_buffer}
            snapshot = {oid: entry for oid, entry in book_observation_pending.items()
                        if entry[0] not in busy}
            if not snapshot:
                return
            for oid in snapshot:
                book_observation_pending.pop(oid)
            window = getattr(blend_refresher, "_admission", None)
            releases = {entry[0]: window.released.get(entry[0], 0) if window else 0
                        for entry in snapshot.values()}
        prices.flush_work += 1  # observation work also obeys the flush cadence
        groups = {}
        for oid, (eid, value, bound, mark, _ticker, _signature) in snapshot.items():
            groups.setdefault(eid, {})[oid] = (value, bound, mark)

        async def validate(event_ids):
            async with buffer_lock:
                owned = (prices.held_events(blend_refresher)
                         if prices.stamping is not None and not prices.stamping.done() else set())
                if owned is None or getattr(blend_refresher, "_admission", None) is not window:
                    return set()
                # A price change always wins; optional observation work never
                # borrows or advances its pending stamp's snapshot.
                busy = {event_id_by_outcome.get(oid) for oid in price_buffer}
                allowed = set()
                for eid in event_ids:
                    if (eid in owned or eid in busy or eid not in live_event_ids
                            or eid not in blend_refresher.preview_events
                            or (window and window.released.get(eid, 0) != releases[eid])):
                        continue
                    if all(event_id_by_outcome.get(oid) == eid
                           and oid not in non_blend_outcome_ids
                           and market_id_by_outcome.get(oid) not in prices.settled_market_ids
                           and observation_signature(entry[4]) == entry[5]
                           for oid, entry in snapshot.items() if entry[0] == eid):
                        allowed.add(eid)
                return allowed

        async def restore():
            async with buffer_lock:
                for oid, entry in snapshot.items():
                    # Newer arrivals own the slot. Never re-date the retry.
                    book_observation_pending.setdefault(oid, entry)
                book_observation_wake.set()

        try:
            accepted = await blend_refresher.preview_accepted_observations(groups, validate)
        except asyncio.CancelledError:
            await restore()
            raise
        if accepted is False:
            await restore()
            return
        held = getattr(blend_refresher, "held_quotes", None)
        if held is not None and any(entry[2] == getattr(held, "_database_bound", None)
                                    for entry in snapshot.values()):
            # No price transaction may have sampled during a quiet period.
            # This sample is for FUTURE input only, never the drained snapshot.
            await held.sample_database_clock(get_task_session)

    # Shared by every auxiliary socket and the main/fallback open-leg route.
    # Wait before opening a session; unwind the transaction before the permit.
    open_grade_admission = asyncio.Semaphore(OPEN_CONTRACT_GRADE_CONCURRENCY)

    async def handle_open_contract_lifecycle(ticker: str, msg: dict, ids=None):
        """#10022: one open-contract leg, graded by its own frame — never the
        two-sided write below (see `ws_open_contracts`). #10090: ``ids`` were
        captured when the frame was accepted, before any scope change."""
        if not open_contract_settlement_enabled():
            return  # the undo line: prices only, settlement left to REST
        verdict = lifecycle_verdict(msg)
        if verdict is None:
            stats["open_contract_lifecycle_unverdicted"] += 1
            return
        market_id, outcome_id = ids if ids is not None else open_contract_ids[ticker]
        try:
            try:
                async with open_grade_admission, get_task_session() as session:
                    graded, resolved = await grade_open_contract_leg(
                        session, market_id=market_id, outcome_id=outcome_id,
                        state=lifecycle_state(msg), result=msg.get("result"),
                    )
                    if graded is not None:
                        queue_market_change(
                            session,
                            market_id=market_id,
                            source="kalshi",
                            outcome_observed_at={graded.id: graded.last_updated},
                        )
                    if resolved is not None:
                        queue_market_change(
                            session,
                            market_id=resolved.id,
                            source="kalshi",
                            outcome_observed_at={},
                            terminal=True,
                            updated_at=resolved.settled_at,
                        )
            finally:
                # #10090 the preview graph cache: the grade writes this leg
                # outside the price write. Committed or not (a cancellation
                # may cut the commit), before any await, no cached read graph
                # keeps its pre-grade row.
                from app.tasks.live_blend_refresh import forget_preview_outcomes

                forget_preview_outcomes(blend_refresher, (outcome_id,))
            if graded is None:
                return
            # A tick still buffered for this leg would be refused by the
            # #5411 guard anyway; dropping it keeps the count honest.
            async with buffer_lock:
                price_buffer.pop(outcome_id, None)
                # #10090: nor is a graded leg ever previewed again.
                preview = getattr(blend_refresher, "market_preview", None)
                if preview is not None:
                    preview.refuse_outcome(outcome_id)
                # #11929: nor does it take another chart point (reached
                # through the refresher, as the preview is).
                history = getattr(blend_refresher, "stream_history", None)
                if history is not None:
                    history.refuse_outcome(outcome_id)
                # #10090: and no held quote outlives it (no phase will carry
                # this leg again to release it). The grade advanced
                # `last_updated`, so the overlay already refuses it meanwhile.
                held = getattr(blend_refresher, "held_quotes", None)
                if held is not None:
                    held.release((outcome_id,))
            stats["open_contract_settlements"] += 1
            if resolved is not None:
                stats["open_contract_markets_resolved"] += 1
            await blend_refresher.publish_market_changes(session)
            logger.info(
                "Kalshi WS: open contract %s graded (won=%s, market %d%s)",
                ticker, verdict[1], market_id,
                " resolved" if resolved is not None else "",
            )
        except Exception:
            stats["errors"] += 1
            logger.exception("Kalshi WS: open-contract settlement error for %s", ticker)

    _UNCAPTURED = object()

    async def handle_shard_lifecycle(msg: dict, *, client=None, ids=_UNCAPTURED):
        """An open-contract connection grades its own legs and nothing else: a
        linked-slate frame is the game socket's to handle, exactly once."""
        if client is not None:
            if not lifecycle_admitted(client, msg):
                return
            if client.pair_lock is not None:
                async with client.pair_lock:
                    return await handle_shard_lifecycle(msg, ids=ids)
        ticker = (msg.get("market_ticker") or "").upper()
        if ids is not _UNCAPTURED:
            if ids is not None:
                await handle_open_contract_lifecycle(ticker, msg, ids=ids)
            return
        if ticker in open_contract_ids and ticker not in ticker_to_ids:
            await handle_open_contract_lifecycle(ticker, msg)

    async def prepare_shard_lifecycle(msg: dict, *, client=None):
        """Defer the per-leg grader; it has no buffer-derived closing input.

        #10090: the leg's identity is captured here, at acceptance, so a scope
        change before the deferred grade runs cannot re-route or lose it.
        """
        ticker = (msg.get("market_ticker") or "").upper()
        ids = (
            open_contract_ids.get(ticker) if ticker not in ticker_to_ids else None
        )
        return functools.partial(handle_shard_lifecycle, client=client, ids=ids)

    async def prepare_lifecycle(msg: dict, *, client=None):
        """Capture closing inputs before deferring slow settlement work (#10667)."""
        from functools import partial

        ticker = (msg.get("market_ticker") or "").upper()
        parts = ticker.rsplit("-", 1)
        closing_price = _UNCAPTURED
        # #10090: and the route, so a scope change before the deferred write
        # runs cannot re-route or drop a frame already accepted.
        # #10090: as in `handle_lifecycle`, a connection's frame takes the
        # two-sided write only for a ticker the slate still maps.
        if ticker in open_contract_ids and ticker not in ticker_to_ids:
            route = ("open", open_contract_ids[ticker])
        elif (
            len(parts) == 2 and parts[0] in market_id_by_ext
            and (client is None or ticker in ticker_to_ids)
        ):
            route = ("linked", market_id_by_ext[parts[0]])
        else:
            route = None
        if (
            not (ticker in open_contract_ids and ticker not in ticker_to_ids)
            and is_terminal(msg.get("status", ""))
            and len(parts) == 2
            and parts[0] in market_id_by_ext
        ):
            # #10090: terminal acceptance withdraws current-book authority
            # before deferred settlement work or a lock wait can run.
            owner = ticker_owner.get(ticker)
            if (ticker.startswith("KXATPCHALLENGERMATCH-")
                    and route is not None and route[0] == "linked"
                    and (client is None or owner is None or owner is client
                         or owner is client.pair)):
                prices.settled_market_ids.add(market_id_by_ext[parts[0]])
            async with buffer_lock:
                ids = ticker_to_ids.get(ticker)
                buffered = price_buffer.get(ids[1]) if ids else None
                closing_price = buffered[0] if buffered else None
        return partial(
            handle_lifecycle, closing_price=closing_price, client=client, route=route,
        )

    async def handle_lifecycle(
        msg: dict, *, closing_price=_UNCAPTURED, client=None, route=_UNCAPTURED,
    ):
        ticker = (msg.get("market_ticker") or "").upper()
        # #10022: an open contract is never in the lifecycle map (its event
        # ticker is not the linked slate's), so it is routed before the
        # two-sided handler can see it. `open_contract_ids` already excludes
        # every ticker the linked slate carries.
        if route is _UNCAPTURED:
            parts = ticker.rsplit("-", 1)
            # #10090: a connection keeps the tickers that left scope until it
            # retires, so its frames take the two-sided write only for a
            # ticker the slate still maps, as every subscribed ticker was.
            if ticker in open_contract_ids and ticker not in ticker_to_ids:
                route = ("open", open_contract_ids[ticker])
            elif (
                len(parts) == 2 and parts[0] in market_id_by_ext
                and (client is None or ticker in ticker_to_ids)
            ):
                route = ("linked", market_id_by_ext[parts[0]])
            else:
                route = None
        if client is not None:
            if not lifecycle_admitted(client, msg):
                return
            if client.pair_lock is not None:
                async with client.pair_lock:
                    return await handle_lifecycle(
                        msg, closing_price=closing_price, route=route,
                    )
        status = msg.get("status", "")
        result = msg.get("result")

        if route is not None and route[0] == "open":
            await handle_open_contract_lifecycle(ticker, msg, ids=route[1])
            return

        # CAL-P049 (#1818): this writes FuturesMarket.status='resolved', so it is
        # the same class as the poll's inverted tuple — it missed ``determined``.
        # Reads the one measured set now (app/utils/kalshi_market_status.py).
        if not is_terminal(status):
            return

        if route is None:
            return
        market_id = route[1]

        # #10090: from the terminal frame on, this market's legs take no held
        # overlay (`admit_held_phase`) and none already held survives. The
        # write below sets `is_winner` but leaves `last_updated` alone, so no
        # stored row would ever read as newer than a held quote, and a held
        # stamp's basis would outrank every later reading of these rows.
        # Before the write, the safe direction: a failed write costs only the
        # fast path; the buffered price still goes through the ordinary write.
        async with buffer_lock:
            prices.settled_market_ids.add(market_id)
            held = getattr(blend_refresher, "held_quotes", None)
            if held is not None:
                held.release(
                    oid for oid, mid in market_id_by_outcome.items() if mid == market_id
                )

        # Direct callers retain the original capture path. Prepared callbacks
        # carry an explicit value, including None, captured before offloading.
        if closing_price is _UNCAPTURED:
            async with buffer_lock:
                ids = ticker_to_ids.get(ticker)
                buffered = price_buffer.get(ids[1]) if ids else None
                closing_price = buffered[0] if buffered else None

        try:
            try:
                async with get_task_session() as session:
                    settled = (
                        await session.execute(
                            update(FuturesMarket)
                            .execution_options(synchronize_session=False)
                            .where(FuturesMarket.id == market_id)
                            .values(
                                status="resolved",
                                **settled_values(FuturesMarket.settled_at),
                            )
                            .returning(FuturesMarket.id, FuturesMarket.settled_at)
                        )
                    ).first()
                    # #9484: the terminal invalidation carries the stored
                    # `settled_at` this write returned, and only if it returned
                    # one. It mirrors exactly what REST will now serve for the
                    # market; clients refetch and apply their settlement guards.
                    if settled is not None:
                        queue_market_change(
                            session,
                            market_id=settled.id,
                            source="kalshi",
                            outcome_observed_at={},
                            terminal=True,
                            updated_at=settled.settled_at,
                        )

                    if result in ("yes", "no"):
                        is_winner = result == "yes"
                        # Set is_winner on the settling outcome
                        await session.execute(
                            update(FuturesOutcome)
                            .where(
                                FuturesOutcome.market_id == market_id,
                                FuturesOutcome.external_id == ticker,
                            )
                            .values(
                                is_winner=is_winner,
                                calibration_probability=closing_price,
                            )
                        )
                        # Set is_winner=False on the opposite outcome
                        await session.execute(
                            update(FuturesOutcome)
                            .where(
                                FuturesOutcome.market_id == market_id,
                                FuturesOutcome.external_id != ticker,
                            )
                            .values(
                                is_winner=not is_winner,
                                calibration_probability=(
                                    1.0 - closing_price if closing_price else None
                                ),
                            )
                        )
            finally:
                # #10090 the preview graph cache: committed or not (a
                # cancellation may cut the commit), before any await, no
                # cached read graph keeps these legs' pre-settlement rows.
                from app.tasks.live_blend_refresh import forget_preview_outcomes

                forget_preview_outcomes(
                    blend_refresher,
                    (oid for oid, mid in market_id_by_outcome.items() if mid == market_id),
                )

            stats["settlements"] += 1
            await blend_refresher.publish_market_changes(session)
            logger.info(
                "Kalshi WS: %s settled (result=%s, closing=%.3f)",
                ticker, result, closing_price or 0,
            )
        except Exception:
            stats["errors"] += 1
            logger.exception("Kalshi WS: settlement error for %s", ticker)

    # -- Connections (#10090) --
    # Steady clients by kind; a replaced or retired client leaves these lists
    # at once and stays in `retiring` until its reader has stopped and drained.
    # `game_clients` is declared above, with the bundled-pair proof readers
    # that are installed before adoption.
    open_clients: list[_KalshiClient] = []
    retiring: list[_KalshiClient] = []
    handoff_tasks: set[asyncio.Task] = set()
    retired_messages = {"game": 0, "open": 0}

    def start_client(tickers, kind, *, prepared=True, predecessor=None):
        sock = KalshiWebSocket()
        sock.exact_trace = exact_trace
        client = _KalshiClient(sock, tickers, kind)
        if kind == "game":
            sock.book_tickers = client.tickers & book_population()
        sock.on_ticker = functools.partial(handle_ticker, client=client)
        if kind == "game" and getattr(blend_refresher, "preview_events", ()):
            sock.on_book_observation = functools.partial(handle_book_observation, client=client)
        if kind == "game":
            sock.on_lifecycle = functools.partial(handle_lifecycle, client=client)
            sock.on_lifecycle_prepare = functools.partial(prepare_lifecycle, client=client)
        else:
            sock.on_lifecycle = functools.partial(handle_shard_lifecycle, client=client)
            set_prepared(client, prepared)
        if predecessor is not None:
            # Both deliver every shared settlement until the predecessor stops.
            client.predecessor = predecessor
            client.pair, predecessor.pair = predecessor, client
            client.lifecycle_seen = predecessor.lifecycle_seen = set()
            client.pair_lock = predecessor.pair_lock = asyncio.Lock()
            if predecessor.kind != "game":
                # Inline on both while they overlap; recomputed at retirement.
                set_prepared(predecessor, False)
                set_prepared(client, False)
        # A replacement's set subscribes sorted; startup keeps the read's order.
        tickers = list(tickers) if isinstance(tickers, list) else sorted(tickers)
        if kind == "game":
            run = sock.run(market_tickers=tickers)
        else:
            run = sock.run(market_tickers=tickers, channels=open_contract_channels())
        client.task = asyncio.create_task(run, name=f"kalshi-{kind}-client")
        return client

    def set_prepared(client, prepared):
        """An open shard defers lifecycle only when it alone owns each market
        key (`prepared_shard_indexes`); otherwise inline, the original order."""
        client.sock.on_lifecycle_prepare = (
            functools.partial(prepare_shard_lifecycle, client=client)
            if prepared else None
        )

    async def retire_client(client, successor=None):
        """Stop ``client`` once ``successor`` (if any) has held an acknowledged
        subscription for the overlap, without cancelling callbacks it already
        accepted. Ownership of their shared tickers moves only after it has
        stopped delivering. A successor whose subscription is rejected or never
        acknowledged never retires its predecessor: the refresh rebuilds
        (`refresh_subscription_scope`), which ends both."""
        try:
            if successor is not None:
                subscribed_since = None
                while True:
                    if successor.sock.is_subscribed:
                        if subscribed_since is None:
                            subscribed_since = time.monotonic()
                        if time.monotonic() - subscribed_since >= SUCCESSOR_OVERLAP_SECONDS:
                            break
                    else:
                        subscribed_since = None
                    await asyncio.sleep(min(0.25, SUCCESSOR_OVERLAP_SECONDS))
            await client.sock.retire()
            done, _ = await asyncio.wait({client.task}, timeout=RETIRE_DRAIN_SECONDS)
            if not done:
                logger.error(
                    "Kalshi WS: retiring %s connection still draining after %.0fs; "
                    "cancelling it", client.kind, RETIRE_DRAIN_SECONDS,
                )
                client.task.cancel()
                await asyncio.gather(client.task, return_exceptions=True)
            elif not client.task.cancelled() and client.task.exception() is not None:
                logger.warning(
                    "Kalshi WS: retired %s connection ended with an error",
                    client.kind, exc_info=client.task.exception(),
                )
        finally:
            for ticker, owner in list(ticker_owner.items()):
                if owner is client:
                    if successor is not None and ticker in successor.tickers:
                        ticker_owner[ticker] = successor
                    else:
                        del ticker_owner[ticker]
            if successor is not None:
                successor.predecessor = successor.pair = None
                successor.lifecycle_seen = successor.pair_lock = None
            client.pair = client.lifecycle_seen = client.pair_lock = None
            if client in retiring:
                retiring.remove(client)
            retired_messages[client.kind] += client.sock.stats.get("messages", 0)
            if client.kind != "game":
                with contextlib.suppress(Exception):
                    refresh_prepared(open_contract_ids)

    def launch_retire(client, successor=None):
        retiring.append(client)
        task = asyncio.create_task(
            retire_client(client, successor), name="kalshi-client-handoff",
        )
        handoff_tasks.add(task)
        task.add_done_callback(handoff_tasks.discard)

    def claim_tickers(client, scope):
        """Point each in-scope ticker ``client`` carries at its writer: still
        the predecessor for a ticker both carry, until the successor's first
        frame for it (`handle_ticker`) or the predecessor's retirement."""
        pred = client.predecessor
        for ticker in client.tickers & scope:
            if (
                pred is not None and ticker in pred.tickers
                and ticker_owner.get(ticker) in (None, pred)
            ):
                ticker_owner[ticker] = pred
            else:
                ticker_owner[ticker] = client

    def game_messages():
        return retired_messages["game"] + sum(
            c.sock.stats.get("messages", 0)
            for c in (*game_clients, *retiring) if c.kind == "game"
        )

    def game_connected():
        return any(c.sock.is_connected for c in game_clients)

    def book_population() -> frozenset:
        """#10090 — the linked winner legs (the blend's own eligibility) of
        events live now, independent of who is reading them, within the cap.
        Live games take the cap before quote-only events do."""
        if not kalshi_direct_book_enabled():
            return frozenset()
        eligible = sorted(
            (
                ticker for ticker, (_market_id, outcome_id) in ticker_to_ids.items()
                if outcome_id not in non_blend_outcome_ids
                and event_id_by_outcome.get(outcome_id) in live_event_ids
            ),
            key=lambda ticker: (
                event_id_by_outcome.get(ticker_to_ids[ticker][1])
                in quote_only_event_ids,
                ticker,
            ),
        )
        cap = kalshi_book_max_tickers()
        if len(eligible) > cap:
            stats["book_over_cap"] = len(eligible) - cap
        return frozenset(eligible[:cap])

    async def refresh_books():
        population = book_population()
        stats["book_tickers"] = len(population)
        for client in list(game_clients):
            try:
                await client.sock.set_book_tickers(client.tickers & population)
            except Exception:
                logger.warning(
                    "Kalshi WS: order book membership update failed; ticker "
                    "summaries carry on", exc_info=True,
                )

    # -- Periodic flush task --
    # #10090: start to start, so the flush's own work is not added to the
    # interval; see `run_flush_cadence` for what it preserves.
    # #10657: set before the loop is cancelled, so a cancellation lost inside
    # a flush still ends the loop at its next turn (`run_flush_cadence`).
    loops_stop = asyncio.Event()

    # #10090: each flush's duration, and its publish and stamp time, for the
    # stats line (`_FlushTimings`; the price save is timed by `prices`).
    # `refresh_pending` stamps through `self.refresh`, so it is timed there.
    for name, bucket in (
        ("publish_market_changes", "publish"),
        ("refresh", "stamp"),
    ):
        method = getattr(blend_refresher, name, None)
        if method is not None:
            setattr(blend_refresher, name, flush_timings.timed(bucket, method))

    # #10090: an in-place scope change swaps the maps between flushes, never
    # under one that planned its phases from the previous maps.
    flush_gate = asyncio.Lock()
    from app.tasks.ws_observation_drain import ObservationDrain
    observation_drain = ObservationDrain(
        flush_book_observations, lambda: bool(book_observation_pending),
        book_observation_wake, flush_period,
    )

    async def timed_flush(flush_started):
        async with flush_gate:
            started = time.monotonic()
            try:
                return await observation_drain.run_with(lambda: flush_prices(flush_started))
            finally:
                flush_timings.flushed(time.monotonic() - started)

    async def flush_loop():
        # #10090: an accepted winner quote after an empty probe starts the
        # unused period now; actual work still starts at most once per period.
        idle_wake = dict(wake=flush_wake, work_count=lambda: prices.flush_work)
        if failed_retry is None:
            await run_flush_cadence(
                timed_flush, flush_period, stop=loops_stop, **idle_wake,
            )
        else:
            await run_flush_cadence(
                timed_flush, flush_period, stop=loops_stop,
                failed_retry_interval_s=failed_retry, **idle_wake,
            )

    # -- Periodic stats logging --
    async def stats_loop():
        while True:
            await asyncio.sleep(60)
            # Q504-b: the blend counters ride along. `stamped` and `no_reading`
            # are the difference between "the socket is delivering prices" and
            # "the number on the card is moving", and on 2026-09-01 only the
            # first of those was observable — the fast lane was streaming
            # 10,098 prices into `futures_outcomes` while every tennis event's
            # last mile returned None, invisibly, for hours.
            blend = blend_refresher.stats
            stamp_spans = getattr(blend_refresher, "stamp_spans", None)
            logger.info(
                "Kalshi WS: %d updates, %d flushes, %d settlements, %d errors, "
                "%d msgs | blend stamped=%d no_reading=%d throttled=%d errors=%d "
                "lock_skipped=%d unobserved=%d stale=%d "
                "publish_errors=%d publish_not_sent=%d publish_keep_failed=%d "
                "publish_unanswered=%d | %s deferred=%d "
                "preempted=%d beside=%d fenced=%d live=%d book=%d quotes=%d "
                "resnapshots=%d quote_priority=%d probe_refused=%d "
                "bundled_refused=%d parked=%d history_points=%d "
                "history_keepalive=%d history_keepalive_errors=%d "
                "history_capped=%d history_skipped=%d history_refused=%d "
                "history_errors=%d skipped_locked=%d | %s",
                stats["price_updates"], stats["flushes"],
                stats["settlements"], stats["errors"],
                game_messages(),
                blend["stamped"], blend["no_reading"],
                blend["throttled"], blend["errors"],
                blend.get("lock_skipped", 0),
                blend.get("unobserved_skipped", 0),
                # #8910: readings refused as older than the stored observation.
                blend.get("stale_readings_refused", 0),
                # #15441: committed-frame publish failures and their three kinds.
                blend.get("publish_errors", 0),
                blend.get("publish_errors_not_sent", 0),
                blend.get("publish_errors_keep_failed", 0),
                blend.get("publish_errors_unanswered", 0),
                # #10090: this minute's flush phases, then cumulative deferrals.
                flush_timings.line(), stats["budget_deferred"],
                stats["live_preempted"], stats["live_beside"], stats["stamp_fenced"],
                len(live_event_ids),
                # #10090 direct book: tickers carried, quotes taken, resyncs.
                stats.get("book_tickers", 0),
                sum(c.sock.stats.get("book_quotes", 0) for c in game_clients),
                sum(c.sock.stats.get("book_resnapshots", 0) for c in game_clients),
                # #10090: of `live`, the not-live events lifted by their quotes.
                len(quote_only_event_ids),
                stats["short_probe_refused"],
                # #11317: of no_reading, the bundled-pair proof's refusals;
                # then the refused pairs parked until an input changes.
                blend.get("bundled_refused", 0),
                len(getattr(blend_refresher, "_book_refused", ())),
                # #11929: chart points the flush wrote; due legs the per-market
                # cap held for a later minute; ticks not due (under a point,
                # inside 5 min); settled/graded refusals; failed inserts.
                # Cumulative for the run, like `updates`.
                stream_history.stats["history_points"],
                # #11929 keep-alive: points for live legs whose price sat
                # still 15 min (`keepalive_pass` below); failed passes.
                stream_history.stats["history_keepalive"],
                stream_history.stats["history_keepalive_errors"],
                stream_history.stats["history_capped"],
                stream_history.stats["history_skipped"],
                stream_history.stats["history_refused"],
                stream_history.stats["history_errors"],
                # #10090: price rows a row lock elsewhere held back (with their
                # unit) while the rest of their phase committed.
                stats.get("price_rows_skipped_locked", 0),
                # #10090: this minute's stamp transactions and where their time
                # went (`live_blend_refresh.StampSpans`), last on the line.
                stamp_spans.line() if stamp_spans is not None else "stamp_tx -",
            )
            flush_timings.reset()
            if stamp_spans is not None:
                stamp_spans.reset()
            _report_liveness(
                "kalshi", "streaming" if game_connected() else "disconnected",
                legs=len(market_tickers),
                msgs=game_messages(),
                stamped=blend["stamped"],
                no_reading=blend["no_reading"],
            )
            # #11929 keep-alive: its own session and transaction, after the
            # minute line, outside the flush gate. Failures are counted inside.
            if stream_history.keepalive:
                try:
                    await stream_history.keepalive_pass(
                        get_task_session, await keepalive_legs(),
                    )
                except Exception:  # noqa: BLE001 — never the stats heartbeat
                    stream_history.stats["history_keepalive_errors"] += 1
                    logger.warning("Kalshi WS: keep-alive pass failed", exc_info=True)
            # #11929 27-B: observed spans, after the keep-alive, in their own
            # session and transaction. Failures are counted inside.
            if observed_spans.enabled:
                try:
                    await observed_spans.tick(get_task_session, await span_legs())
                except Exception:  # noqa: BLE001 — never the stats heartbeat
                    observed_spans.stats["spans_errors"] += 1
                    logger.warning("Kalshi WS: observed spans tick failed", exc_info=True)
                logger.info("Kalshi WS spans: %s", observed_spans.line())

    async def span_legs():
        """#11929 27-B: outcome ids on a SUBSCRIBED connection that received a
        frame within `SPAN_LIFE_S` (Alex: a silently dropped subscription never
        prints "unchanged"). The keep-alive's population, minus silent
        connections."""
        from app.utils.stream_observed_spans import SPAN_LIFE_S

        now = time.monotonic()
        legs = []
        for clients, ids in (
            (list(game_clients), ticker_to_ids),
            (list(open_clients), open_contract_ids),
        ):
            for client in clients:
                sock = client.sock
                if not getattr(sock, "is_subscribed", False):
                    continue
                last = getattr(sock, "last_message_at", None)
                if last is None or now - last > SPAN_LIFE_S:
                    continue
                for ticker in client.tickers:
                    pair = ids.get(ticker)
                    if pair is not None:
                        legs.append(pair[1])
                await asyncio.sleep(0)
        return legs

    async def keepalive_legs():
        """#11929: (outcome_id, market_id) of every leg a SUBSCRIBED connection
        carries now — game clients through the slate map, open-contract clients
        through theirs. A ticker that left scope is unmapped, so not live; a
        disconnected client's legs are not being read, so no point."""
        legs = []
        for clients, ids in (
            (list(game_clients), ticker_to_ids),
            (list(open_clients), open_contract_ids),
        ):
            for client in clients:
                if not getattr(client.sock, "is_subscribed", False):
                    continue
                for ticker in client.tickers:
                    pair = ids.get(ticker)
                    if pair is not None:
                        legs.append((pair[1], pair[0]))
                await asyncio.sleep(0)
        return legs

    flush_task = asyncio.create_task(flush_loop(), name="kalshi-flush-loop")
    stats_task = asyncio.create_task(stats_loop(), name="kalshi-stats-loop")

    # #9484: the open-contract connections, admitted beside the game socket and
    # torn down in the `finally` on every exit path. #10022: they also carry
    # `market_lifecycle_v2`, routed to the PER-LEG grader (never the two-sided
    # handler — see `ws_open_contracts`). #10090: `open_clients`.

    def open_policy():
        # Callback/subscription policy. A switch takes the full rebuild.
        return (
            open_contract_prices_enabled(), open_contract_settlement_enabled(),
            tuple(open_contract_channels()),
        )

    def refresh_prepared(scope_ids, scope=None):
        # One frozenset for every client (it was rebuilt per client).
        if scope is None:
            scope = frozenset(scope_ids)
        layout = [sorted(c.tickers & scope) for c in open_clients]
        prepared = prepared_shard_indexes(scope_ids, layout)
        for index, client in enumerate(open_clients):
            if client.predecessor is None:
                set_prepared(client, index in prepared)

    async def admit_open_contracts():
        ids, bridge, failed, bridge_failed = (
            preread if preread is not None else await read_open_contracts()
        )
        current["open_policy"] = open_policy()
        current["bridge"] = dict(bridge)
        stats["open_contract_admission_error"] = failed
        stats["open_contract_bridge_error"] = bridge_failed
        # #9484: their event is re-stamped after a flush exactly like a slate
        # leg's (`event_ids_for_outcomes` in `flush_prices`). Never overwrites a
        # slate entry — the map excluded every ticker the slate carries.
        for outcome_id, event_id in bridge.items():
            event_id_by_outcome.setdefault(outcome_id, event_id)
            # Bridge candidates passed canonical winner admission; keep this
            # new/refreshed map member speaking even if an old entry existed.
            non_blend_outcome_ids.discard(outcome_id)
            headline_aux_outcome_ids.discard(outcome_id)
        stats["open_contract_bridged_outcomes"] = len(bridge)
        stats["open_contract_bridged_events"] = len(set(bridge.values()))
        # An open contract's field is re-ranked like a linked one's.
        market_id_by_outcome.update(
            (outcome_id, market_id) for market_id, outcome_id in ids.values()
        )
        open_contract_outcome_ids.update(oid for _, oid in ids.values())
        open_contract_ids.update(ids)
        if exact_trace is not None:
            with contextlib.suppress(Exception):
                exact_trace.admission(
                    ticker_to_ids, open_contract_ids, event_id_by_outcome, phase="OPEN_ADMISSION",
                    open_status=("UNAVAILABLE_READ_FAILED" if failed
                                 else "SELECTED" if open_contract_prices_enabled() else "DISABLED"),
                )
        shards = shard_tickers(ids)
        stats["open_contract_tickers"] = len(ids)
        stats["open_contract_connections"] = len(shards)
        prepared_shards = prepared_shard_indexes(ids, shards)
        for shard_index, shard in enumerate(shards):
            client = start_client(
                shard, "open", prepared=shard_index in prepared_shards,
            )
            open_clients.append(client)
            claim_tickers(client, frozenset(ids))
        if ids:
            logger.info(
                "Kalshi WS: %d open-contract tickers over %d connection(s)",
                len(ids), len(shards),
            )
        # #10090: the slate and ~74k open contracts are the long-lived heap;
        # freeze them out of the full collections, as the Polymarket process
        # does. Unfrozen, every full collection walked them: 197-255 ms loop
        # freezes every ~5-7 minutes (production 11/01 05:10-05:46Z).
        from app.utils.ws_gc import refreeze_long_lived

        refreeze_long_lived("kalshi")

    admission_task = asyncio.create_task(admit_open_contracts())

    def apply_scope(linked, maps, ids, bridge, game_plan, open_plan):
        """#10090 — install a changed scope without tearing down the run.

        Synchronous from the first map write to the last task start, so no
        handler, flush or watcher ever reads half of it. Buffered prices whose
        outcome left scope keep their event/market identities until written:
        that is debt the flush still owes, exactly as the final drain paid it.
        """
        new_by_ext, new_by_market, new_ids = maps
        buffered = set(price_buffer)
        by_outcome = {
            oid: new_by_market[mid] for mid, oid in new_ids.values()
            if mid in new_by_market
        }
        market_by_outcome = {oid: mid for mid, oid in new_ids.values()}
        ticker_by_market = {mid: ticker for ticker, mid in new_by_ext.items()}
        non_blend = {
            oid for oid, mid in market_by_outcome.items()
            if kalshi_non_speaking_ticker(ticker_by_market.get(mid))
        }
        aux = {
            oid for oid, mid in market_by_outcome.items()
            if kalshi_headline_aux_ticker(ticker_by_market.get(mid))
        }
        for oid, event_id in bridge.items():
            by_outcome.setdefault(oid, event_id)
            non_blend.discard(oid)
            aux.discard(oid)
        market_by_outcome.update((oid, mid) for mid, oid in ids.values())
        open_oids = {oid for _, oid in ids.values()}
        fresh = set(market_by_outcome) | set(by_outcome)
        for oid in buffered - fresh:
            if oid in event_id_by_outcome:
                by_outcome[oid] = event_id_by_outcome[oid]
            if oid in market_id_by_outcome:
                market_by_outcome[oid] = market_id_by_outcome[oid]
            if oid in non_blend_outcome_ids:
                non_blend.add(oid)
            if oid in headline_aux_outcome_ids:
                aux.add(oid)
            if oid in open_contract_outcome_ids:
                open_oids.add(oid)

        for target, value in (
            (market_id_by_ext, new_by_ext), (event_id_by_market, new_by_market),
            (ticker_to_ids, new_ids), (event_id_by_outcome, by_outcome),
            (market_id_by_outcome, market_by_outcome), (open_contract_ids, ids),
        ):
            target.clear()
            target.update(value)
        for target, value in (
            (non_blend_outcome_ids, non_blend), (open_contract_outcome_ids, open_oids),
            (headline_aux_outcome_ids, aux),
            (legged_market_ids, {mid for mid, _ in new_ids.values()}),
        ):
            target.clear()
            target.update(value)
        market_tickers[:] = list(new_ids)
        current["linked"] = linked
        current["bridge"] = dict(bridge)

        changed = {"kept": 0, "replaced": 0, "started": 0, "retired": 0}
        game_scope, open_scope = frozenset(new_ids), frozenset(ids)
        for kind, clients, plan, scope in (
            ("game", game_clients, game_plan, game_scope),
            ("open", open_clients, open_plan, open_scope),
        ):
            keep, replace, start, retire = plan
            steady = []
            for index, client in enumerate(clients):
                if index in replace:
                    successor = start_client(replace[index], kind, predecessor=client)
                    launch_retire(client, successor)
                    steady.append(successor)
                elif index in retire:
                    launch_retire(client)
                else:
                    steady.append(client)
            steady.extend(start_client(tickers, kind) for tickers in start)
            clients[:] = steady
            changed["kept"] += len(keep)
            changed["replaced"] += len(replace)
            changed["started"] += len(start)
            changed["retired"] += len(retire)
        # Built once: inside the comprehension it was rebuilt per owned ticker,
        # quadratic in ~44k tickers — a ~93 s frozen loop in production (v5614).
        in_scope = game_scope | open_scope
        for ticker in [t for t in ticker_owner if t not in in_scope]:
            del ticker_owner[ticker]
        # Each client claims only within its own arm: a kept open shard still
        # physically carries a ticker that moved to the game arm, and must not
        # take it back from the game connection that now streams it.
        for client in game_clients:
            claim_tickers(client, game_scope)
        for client in open_clients:
            claim_tickers(client, open_scope)
        refresh_prepared(ids, open_scope)

        stats["tickers_subscribed"] = len(new_ids)
        stats["open_contract_tickers"] = len(ids)
        stats["open_contract_connections"] = len(open_clients)
        stats["open_contract_bridged_outcomes"] = len(bridge)
        stats["open_contract_bridged_events"] = len(set(bridge.values()))
        stats["scope_in_place"] = stats.get("scope_in_place", 0) + 1
        for key, count in changed.items():
            stats[f"clients_{key}"] = stats.get(f"clients_{key}", 0) + count
        if exact_trace is not None:
            with contextlib.suppress(Exception):
                exact_trace.admission(
                    ticker_to_ids, open_contract_ids, event_id_by_outcome,
                    phase="SCOPE_IN_PLACE", open_status="SELECTED",
                )
        return changed

    async def refresh_subscription_scope():
        """``_refresh_subscription_scope``, then the read's freed memory goes back.

        #11218: whatever the verdict, the slate and open-contract reads ran and
        their working set is garbage once the inner call returns.
        """
        verdict = None
        try:
            verdict = await _refresh_subscription_scope()
            return verdict
        finally:
            release_free_heap("kalshi")
            if verdict == "applied":
                # #10090: the installed scope is long-lived; freeze it out of
                # the full collections without paying one (`app/utils/ws_gc.py`).
                from app.utils.ws_gc import refreeze_long_lived

                refreeze_long_lived("kalshi", full=False)

    async def _refresh_subscription_scope():
        """``"keep"``, ``"applied"`` or ``"rebuild"`` (the old full recycle).

        #10090: an unchanged scope keeps everything; a changed one is applied
        in place when the policy is unchanged and the connection bound holds.
        Ended clients, an unfinished or failed admission, a policy switch, a
        busy handoff, or a failed read of a changed slate keep the rebuild.
        """
        if any(client.task.done() for client in open_clients):
            # The old unconditional recycle also repaired an ended auxiliary
            # client. An unchanged mapping cannot certify its lifetime.
            return "rebuild"
        if any(
            client.sock.subscription_failed(SUBSCRIBE_ACK_DEADLINE_SECONDS)
            for client in (*game_clients, *open_clients, *retiring)
        ):
            # A rejected or never-acknowledged subscription may be a silent
            # socket; keeping it would retain exactly what the recycle repaired.
            stats["recycle_reason"] = "subscription"
            return "rebuild"
        # A stalled initial open/bridge read has no working arm to retain.
        # Preserve the old deadline's bounded cleanup/rebuild repair.
        if not admission_task.done():
            return "rebuild"
        if admission_task.cancelled() or admission_task.exception() is not None:
            return "rebuild"  # rebuild a partially admitted arm through the safe path
        try:
            refreshed_rows, refreshed_outcomes = await read_linked_slate()
            linked = linked_scope(refreshed_rows, refreshed_outcomes)
            maps = linked_maps(refreshed_rows, refreshed_outcomes)
            ids, bridge, failed, bridge_failed = await read_open_contracts(maps[2])
        except Exception:
            logger.warning(
                "Kalshi WS: subscription refresh read failed, keeping the subscription",
                exc_info=True,
            )
            return "keep"
        if failed or bridge_failed:
            # No successful full-scope observation: keep working sockets unless
            # the slate itself moved, which the rebuild re-reads in full.
            return "rebuild" if linked != current["linked"] else "keep"
        if open_policy() != current["open_policy"]:
            return "rebuild"
        if not maps[2] and not ids:
            # Nothing left to stream: the rebuild reports `no_markets` exactly
            # as a startup with this scope does.
            return "rebuild"
        if (
            linked == current["linked"] and ids == open_contract_ids
            and bridge == current["bridge"]
        ):
            return "keep"
        game_plan = plan_stable_shards(
            [c.tickers for c in game_clients], maps[2],
            busy={i for i, c in enumerate(game_clients) if c.predecessor is not None},
        )
        open_plan = plan_stable_shards(
            [c.tickers for c in open_clients], ids,
            per_connection=ws_open_contracts.OPEN_CONTRACT_TICKERS_PER_CONNECTION,
            extra=OPEN_CONTRACT_EXTRA_CONNECTIONS,
            busy={i for i, c in enumerate(open_clients) if c.predecessor is not None},
        )
        if game_plan is None or open_plan is None:
            return "rebuild"
        async with flush_gate:
            # #10090: a refresh may outlive its flush; none runs across a swap.
            await prices.join_stamp(blend_refresher)
            changed = apply_scope(linked, maps, ids, bridge, game_plan, open_plan)
        logger.info(
            "Kalshi WS: scope changed in place — %d linked / %d open tickers; "
            "connections kept=%d replaced=%d started=%d retired=%d",
            len(ticker_to_ids), len(open_contract_ids), changed["kept"],
            changed["replaced"], changed["started"], changed["retired"],
        )
        return "applied"

    _report_liveness("kalshi", "subscribing", legs=len(market_tickers))

    # #9462 review: the markets with a ticker on the wire. A market row that
    # exists without an outcome ticker (or gained its winner market after the
    # slate was read) is not among them. #10090: refilled in place by a scope
    # change.
    legged_market_ids = {market_id for market_id, _ in ticker_to_ids.values()}

    # #9418: the slate's live arm, re-read while the socket runs. Same source,
    # same join and same status test as the slate above, so it can only name an
    # event that turned live after the slate was read.
    # #9462 review: read per MARKET, beside the reading the card renders, so
    # an event counts as subscribed only when the leg that feeds its displayed
    # number has a ticker here (`unadmitted_live_events`).
    async def load_unadmitted_live_event_ids():
        async with get_task_session() as session:
            result = await session.execute(
                select(
                    FuturesMarket.event_id,
                    FuturesMarket.id,
                    Event.win_probability_sources["kalshi"],
                )
                .join(Event, FuturesMarket.event_id == Event.id)
                .where(
                    FuturesMarket.source == "kalshi",
                    FuturesMarket.event_id.isnot(None),
                    Event.status == "live",
                )
                .distinct()
            )
            rows = list(result.all())
        live = {row[0] for row in rows}
        quoting = await load_quote_priority_event_ids(live)
        # #10090: the same read names the live games the flush writes first,
        # plus the started, unresolved events whose winner legs quote now.
        # Admission (below) still reads the live rows alone.
        live_event_ids.clear()
        live_event_ids.update(live | quoting)
        quote_only_event_ids.clear()
        quote_only_event_ids.update(quoting - live)
        # #10090: the same read moves the order books onto the live games.
        await refresh_books()
        return unadmitted_live_events(rows, legged_market_ids)

    async def load_quote_priority_event_ids(live):
        """#10090 — events with a recent winner quote that are not ``live``
        but started, unresolved and in `_kalshi_quote_priority_window`. No
        read when nothing outside the live set is quoting; a failed read
        lifts nothing (the live set alone, as before)."""
        quote_priority_due[0] = None
        recent = recently_quoted_event_ids(winner_quoted_at, time.monotonic())
        recent -= live
        # The winner markets themselves: a quoting event's open prop market
        # never stands in for a resolved winner market.
        winner_market_ids = sorted({
            market_id for market_id, outcome_id in ticker_to_ids.values()
            if outcome_id not in non_blend_outcome_ids
            and event_id_by_outcome.get(outcome_id) in recent
        })
        if not winner_market_ids:
            return set()
        # Events that pass every clause but start before the next check are
        # read too, only to time the reread that may lift them at their start.
        horizon = ws_admission.ADMISSION_CHECK_SECONDS
        try:
            async with get_task_session() as session:
                result = await session.execute(
                    select(FuturesMarket.event_id, quote_priority_starts_in())
                    .join(Event, FuturesMarket.event_id == Event.id)
                    .where(
                        FuturesMarket.source == "kalshi",
                        FuturesMarket.id.in_(winner_market_ids),
                        _kalshi_quote_priority_window(horizon),
                    )
                    .distinct()
                )
                rows = [
                    (event_id, float(starts_in)) for event_id, starts_in in result.all()
                    if event_id in recent and starts_in is not None
                ]
            starts = [starts_in for _, starts_in in rows if starts_in > 0]
            if starts:
                quote_priority_due[0] = time.monotonic() + min(starts)
            return {event_id for event_id, starts_in in rows if starts_in <= 0}
        except Exception:
            logger.warning(
                "Kalshi WS: quote-priority read failed; live events only",
                exc_info=True,
            )
            return set()

    def start_watcher():
        # The events this slate tried are held to the timer, as at startup:
        # a scope change re-ran their lookup, so it restarts the baseline.
        return asyncio.create_task(
            watch_for_unadmitted_live_events(
                load_unadmitted_live_event_ids,
                list(event_id_by_market.values()),
                arm="Kalshi",
                started_at=run_started_at,
                wake=admission_wake,
                due=lambda: quote_priority_due[0],
            ),
            name="kalshi-admission-watch",
        )

    # The game client(s) and admission watcher live across routine refreshes;
    # a changed scope is applied in place (#10090). An admission miss, a policy
    # switch or an ended client still returns to the runner, which rebuilds.
    # #9484: an EMPTY ticker list means "every market, both channels" to
    # `KalshiWebSocket.run`, so an open-only run opens no game socket.
    if market_tickers:
        game_clients.append(start_client(market_tickers, "game"))
        claim_tickers(game_clients[0], frozenset(ticker_to_ids))
    watch_task = start_watcher()
    interrupted = None
    admitted = None
    try:
        next_refresh = time.monotonic() + SUBSCRIPTION_REFRESH_SECONDS
        while True:
            waits = {c.task for c in game_clients}
            if watch_task is not None:
                waits.add(watch_task)
            timeout = max(0.0, next_refresh - time.monotonic())
            if waits:
                done, _ = await asyncio.wait(
                    waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED,
                )
            else:
                await asyncio.sleep(timeout)
                done = set()
            if watch_task is not None and watch_task in done:
                finished, watch_task = watch_task, None
                if not finished.cancelled() and finished.exception() is None:
                    admitted = finished.result()
                    # A newly live leg need not tear down every working socket.
                    # Reuse the bounded, ACK-gated scope handoff; only keep it
                    # when the same admission read confirms the leg is mapped.
                    # Failed/unchanged/unadmittable scopes retain the old recycle.
                    if not any(c.task.done() for c in game_clients):
                        verdict = await refresh_subscription_scope()
                        if verdict == "applied":
                            try:
                                remaining = await load_unadmitted_live_event_ids()
                            except Exception:
                                logger.warning(
                                    "Kalshi WS: in-place admission unconfirmed; "
                                    "keeping the admission recycle", exc_info=True,
                                )
                            else:
                                if admitted.isdisjoint(remaining):
                                    stats["admission_in_place"] = (
                                        stats.get("admission_in_place", 0) + 1
                                    )
                                    logger.info(
                                        "Kalshi WS: admitted live events in place: %s",
                                        sorted(admitted)[:20],
                                    )
                                    admitted = None
                                    watch_task = start_watcher()
                                    next_refresh = (
                                        time.monotonic() + SUBSCRIPTION_REFRESH_SECONDS
                                    )
                                    continue
                    break
                logger.error(
                    "WS admission watcher failed; the subscription recycles on its timer",
                    exc_info=None if finished.cancelled() else finished.exception(),
                )
            ended = [c.task for c in game_clients if c.task in done]
            if ended:
                ended[0].result()  # a socket error propagates as it always did
                break
            if time.monotonic() < next_refresh:
                continue
            verdict = await refresh_subscription_scope()
            if verdict == "rebuild":
                stats["status"] = "resubscribe"
                stats.setdefault("recycle_reason", "scope")
                break
            if verdict == "applied":
                await refresh_books()
                # #9418: restart the watcher on the slate this run now streams.
                if watch_task is not None:
                    watch_task.cancel()
                    await asyncio.gather(watch_task, return_exceptions=True)
                watch_task = start_watcher()
            next_refresh = time.monotonic() + SUBSCRIPTION_REFRESH_SECONDS
        if admitted:
            stats["status"] = "resubscribe"
            stats["recycle_reason"] = "admission"
            stats["admitted_event_ids"] = sorted(admitted)[:20]
            logger.info(
                "Kalshi WS: %d live event(s) without a mapped leg for their rendered "
                "price, recycling early: %s",
                len(admitted), sorted(admitted)[:20],
            )
    except asyncio.CancelledError:
        # This is a real shutdown, so it
        # must keep travelling: swallowing it would make `run_kalshi_ws.py`
        # sleep and relaunch a consumer the process is trying to stop. The
        # `finally` below still drains the buffer first.
        raise
    finally:
        # Like the old wait_for recycle, stop and join the game/watcher before
        # draining. Repeated cancellation cannot leave callbacks beside a drain.
        # #10090: handoffs and every game connection, retiring ones included.
        # Snapshot first: a cancelled handoff takes its client out of `retiring`.
        every_client = [*game_clients, *open_clients, *retiring]
        lifetime = [*handoff_tasks]
        if watch_task is not None:
            lifetime.append(watch_task)
        lifetime.extend(c.task for c in every_client if c.kind == "game")
        for task in lifetime:
            if not task.done():
                task.cancel()
        while not all(task.done() for task in lifetime):
            try:
                await asyncio.wait(lifetime)
            except asyncio.CancelledError as exc:
                interrupted = exc
        for task in lifetime:
            if not task.cancelled():
                task.exception()
        loops_stop.set()
        flush_task.cancel()
        stats_task.cancel()
        # #9484: cancelled here, awaited only after the drain below, so a
        # second cancellation landing on that await can never skip the drain.
        admission_task.cancel()
        open_tasks = [c.task for c in every_client if c.kind != "game"]
        for task in open_tasks:
            task.cancel()
        # Q491 repair (CERT-654 BLOCK): the last flush has no successor, so it
        # must RETRY rather than requeue into a buffer nobody will read again.
        try:
            await join_flush_then_drain()
        finally:
            # #9462 review: the drain returns once the price BUFFER is empty,
            # but a price it (or the last flush) committed inside the 2 s
            # throttle is still owed its blend stamp. The next run adopts it.
            try:
                drain_history = getattr(blend_refresher, "drain_history", None)
                if drain_history is not None:
                    await drain_history()
            except asyncio.CancelledError as exc:
                interrupted = exc
            finally:
                stats["history_pending_carried"] = len(getattr(blend_refresher, "_history", ()))
                stats["blend_pending_carried"] = hand_off_pending(blend_refresher)
            stats["open_contract_messages"] = retired_messages["open"] + sum(
                c.sock.stats.get("messages", 0)
                for c in (*open_clients, *retiring) if c.kind != "game"
            )  # a client retired during teardown is already in `retired_messages`
            # #10090: after the drain and hand-off, so the run's last stamps
            # are in the final minute's line.
            with contextlib.suppress(Exception):
                tail_receipts.close_all(
                    "recycle_reset" if stats.get("status") == "resubscribe"
                    else "exit"
                )
            preview_receipt = None
            with contextlib.suppress(Exception):
                preview_receipt = getattr(blend_refresher, "preview_receipt", None)
                if preview_receipt is not None:
                    preview_receipt.close()
            _flush_fail = getattr(preview_receipt, "flush_pending_failure", None) if preview_receipt is not None else None
            if _flush_fail is not None:
                _flush_deadline = time.monotonic() + 1.0
                _flush_task = asyncio.create_task(_flush_fail())
                try:
                    await asyncio.wait_for(asyncio.shield(_flush_task), timeout=1.0)
                except asyncio.CancelledError as exc:
                    interrupted = interrupted or exc
                    while not _flush_task.done():
                        _rem = _flush_deadline - time.monotonic()
                        if _rem <= 0:
                            break
                        try:
                            await asyncio.wait_for(asyncio.shield(_flush_task), timeout=_rem)
                        except asyncio.TimeoutError:
                            break
                        except asyncio.CancelledError:
                            continue
                        except Exception:
                            break
                except Exception:
                    # Shutdown flush is best-effort and bounded to 1.0s; proceed to task cleanup.
                    pass
                finally:
                    if not _flush_task.done():
                        _flush_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await _flush_task
            await asyncio.gather(admission_task, *open_tasks, return_exceptions=True)
            # #10657: reaped after the drain like the tasks above — a loop
            # that lost its cancellation must end here, not outlive the run
            # and keep calling into its closed sessions.
            stats["loops_unreaped"] = await reap_stopped_loops(
                "kalshi", (flush_task, stats_task),
            )
            # #11929 27-B: after the stats loop is reaped (no tick can race
            # it), every open span closes at its last tick alive. A failure or
            # an interrupt leaves them for the next run's `recover`.
            try:
                stats["spans_closed_at_exit"] = await observed_spans.close_all(
                    get_task_session,
                )
            except asyncio.CancelledError as exc:
                interrupted = interrupted or exc
        if interrupted is not None:
            raise interrupted

    logger.info("Kalshi WS consumer exiting: %s", stats)
    return stats


async def _run_kalshi_ws_shadow_consumer():
    """#836 Batch 2 (SHADOW): widened lifecycle-only grader that records its
    verdict to Redis (NEVER is_winner). Subscribes to ALL markets' settlement
    lifecycle (not the price `ticker` firehose) so every Kalshi settlement is
    graded in real time — into the shadow store, for the automated comparison.

    Runs ONLY when the `bainluck:ws_shadow_enabled` flag is on (deploy-dark).
    The authoritative `_run_kalshi_ws_consumer` is untouched and keeps owning
    `is_winner`.
    """
    from app.services.kalshi_ws import KalshiWebSocket
    from app.services.ws_shadow import (
        is_ws_shadow_enabled, verdict_from_lifecycle, record_shadow_verdict,
    )

    if not await is_ws_shadow_enabled():
        return {"status": "shadow_disabled"}

    api_key_id = os.getenv("KALSHI_API_KEY_ID")
    has_key = os.getenv("KALSHI_RSA_PRIVATE_KEY") or os.getenv("KALSHI_PRIVATE_KEY_PATH")
    if not api_key_id or not has_key:
        return {"status": "skipped", "reason": "no_credentials"}

    ws = KalshiWebSocket()
    stats = {"shadow_verdicts": 0, "errors": 0}

    async def handle_lifecycle_shadow(msg: dict):
        parsed = verdict_from_lifecycle(msg)
        if not parsed:
            return
        ticker, is_winner = parsed
        try:
            # SHADOW ONLY — keyed by the settled ticker's external_id; the
            # comparison joins FuturesOutcome.external_id == ticker exactly, so
            # no rsplit / event resolution is needed here.
            await record_shadow_verdict(ticker, is_winner)
            stats["shadow_verdicts"] += 1
        except Exception:
            stats["errors"] += 1

    ws.on_lifecycle = handle_lifecycle_shadow
    # lifecycle-only + all markets: settlement trickle, NOT the price ticker firehose
    try:
        await ws.run(channels=["market_lifecycle_v2"], subscribe_all=True)
    except asyncio.CancelledError:
        raise  # shutdown must stop the runner, not restart it (CERT-491)
    logger.info("Kalshi WS SHADOW consumer exiting: %s", stats)
    return stats
