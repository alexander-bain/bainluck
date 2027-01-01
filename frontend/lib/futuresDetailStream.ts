import type { ApiError } from './api';
import type { FuturesMarketDetailResponse, FuturesHistoryResponse } from './types';
import { effectiveRepresentation } from './verifiedTitleDetail';
import { FULL_HISTORY_RANGE, servedFullRange, type HistoryRangeRequest } from './historyRange';

// PostgreSQL observation clocks retain microseconds. Date.parse alone truncates
// distinct observations within the same millisecond into an apparent tie.
const instant = (value: string | null | undefined): number | null => {
  const match = value?.match(/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$/);
  if (!match) return null;
  const seconds = Date.parse(match[1] + match[3]);
  const micros = Number((match[2] ?? '').padEnd(6, '0').slice(0, 6));
  return Number.isFinite(seconds) ? seconds * 1000 + micros : null;
};

export function futuresDetailSettled(market: FuturesMarketDetailResponse): boolean {
  return market.status === 'resolved' || market.status === 'closed' || market.outcomes.some(row => row.is_winner === true);
}

const withdrawalsOf = (market: FuturesMarketDetailResponse) =>
  new Map(market.outcomes
    .filter(row => row.probability === null && row.id !== market.lone_quote_withheld_outcome_id)
    .map(row => [row.id, instant(row.last_updated)]));

/** Private absence watermarks never become a fabricated wire observation clock. */
export function createFuturesDetailReconciler(initial: FuturesMarketDetailResponse) {
  let held = initial;
  let withdrawals = withdrawalsOf(initial);
  return {
    current: () => held,
    adopt(incoming: FuturesMarketDetailResponse): FuturesMarketDetailResponse {
      if (incoming.id !== held.id || new Set(incoming.outcomes.map(row => row.id)).size !== incoming.outcomes.length) return held;
      if (futuresDetailSettled(held)) {
        if (!futuresDetailSettled(incoming)) return held;
        const winners = held.outcomes.filter(row => row.is_winner).map(row => row.id).sort().join(',');
        if (winners && incoming.outcomes.filter(row => row.is_winner).map(row => row.id).sort().join(',') !== winners) return held;
      }
      // #10224: the per-row clock fence below is a SOURCE rule. A verified value
      // moves when a sibling venue quotes, under an unchanged `last_updated`, and
      // its `observed_at` is the oldest included observation — not a revision
      // clock. So a verified response, or any change of representation, is one
      // composite answer: adopted whole, never merged row-by-row with the other
      // estimator's retained values. Reads are serial (one inflight), so order of
      // adoption is order of dispatch.
      if (effectiveRepresentation(incoming) !== 'source' || effectiveRepresentation(held) !== 'source') {
        withdrawals = withdrawalsOf(incoming);
        held = incoming;
        return held;
      }
      const before = new Map(held.outcomes.map(row => [row.id, row]));
      const previousLoneQuote = held.lone_quote_withheld_outcome_id;
      const incomingLoneQuote = incoming.lone_quote_withheld_outcome_id;
      const quotePolicyChanged = previousLoneQuote !== incomingLoneQuote;
      let supportedAgain = false;
      if (previousLoneQuote != null && incomingLoneQuote == null && !futuresDetailSettled(incoming)) {
        const pricedCount = incoming.outcomes.filter(row => row.probability !== null).length;
        if (incoming.outcomes.length >= 3 && pricedCount === 1) return held;
        supportedAgain = pricedCount > 0;
      }
      // Mutually exclusive fields are normalized against the WHOLE raw vector:
      // a sibling's new quote or withdrawal can change this row's displayed %
      // without changing this row's observation clock. Never mix two divisors.
      const normalizedChange = incoming.mutually_exclusive && (
        held.outcomes.length !== incoming.outcomes.length || incoming.outcomes.some(row => {
          const prior = before.get(row.id);
          return !prior || (prior.probability !== null && row.probability === null) ||
            (instant(row.last_updated) !== null && (instant(row.last_updated)! > (instant(prior.last_updated) ?? -Infinity)));
        })
      );
      const nextWithdrawals = new Map(withdrawals);
      let preserved = false;
      const outcomes = incoming.outcomes.map(row => {
        const prior = before.get(row.id);
        const after = instant(row.last_updated);
        const loneQuote = row.id === incomingLoneQuote;
        const retain = () => { preserved = true; return prior!; };
        if (!prior) {
          if (row.probability === null && !loneQuote) nextWithdrawals.set(row.id, after);
          return row;
        }
        if ((prior.is_winner === true && row.is_winner !== true) || (prior.is_winner != null && row.is_winner == null)) return retain();
        if (!futuresDetailSettled(held) && futuresDetailSettled(incoming) && row.is_winner !== null) {
          nextWithdrawals.delete(row.id);
          return row;
        }
        const oldClock = instant(prior.last_updated);
        if (row.probability === null) {
          const clocks = [oldClock, nextWithdrawals.get(row.id), after].filter((n): n is number => typeof n === 'number');
          const watermark = Math.max(oldClock ?? -Infinity, nextWithdrawals.get(row.id) ?? -Infinity);
          if (after !== null && after < watermark) return retain();
          // A board-wide refusal leaves this quote's own observation intact.
          if (!loneQuote) nextWithdrawals.set(row.id, clocks.length ? Math.max(...clocks) : null);
          return row;
        }
        if (nextWithdrawals.has(row.id)) {
          const watermark = nextWithdrawals.get(row.id);
          if (after === null || (watermark != null && after <= watermark)) return retain();
          nextWithdrawals.delete(row.id);
        }
        const restoredQuote = supportedAgain && row.id === previousLoneQuote;
        if (oldClock !== null && (after === null || after < oldClock ||
          (after === oldClock && row.probability !== prior.probability && !normalizedChange && !restoredQuote))) return retain();
        return row;
      });
      if (preserved && (incoming.mutually_exclusive || quotePolicyChanged)) return held;
      // A stale retained price cannot acquire the incoming body's new provider.
      if (preserved && (incoming.source !== held.source || incoming.external_id !== held.external_id || incoming.group_id !== held.group_id ||
        JSON.stringify(incoming.bookmakers) !== JSON.stringify(held.bookmakers))) return held;
      withdrawals = nextWithdrawals;
      // `result_state` sums up the rows that came with it. With an older row kept among
      // them it is dropped, and the page works it out from the rows it shows.
      held = preserved
        ? { ...incoming, outcomes, updated_at: held.updated_at, result_state: undefined }
        : incoming;
      return held;
    },
  };
}

// #11186: the range each body THIS client requested itself. Private; never
// written onto the served body, so no wire field is ever fabricated.
const requestedRanges = new WeakMap<FuturesHistoryResponse, HistoryRangeRequest | null>();

/** Record the range a fresh read asked for; returns the same body. */
export function stampHistoryRequest(history: FuturesHistoryResponse, range: HistoryRangeRequest | undefined): FuturesHistoryResponse {
  requestedRanges.set(history, range ?? null);
  return history;
}

/** Whether a held or parent body answers THIS request: market, hours AND
 * requested range. 1M and All share 720 hours on a market younger than 30
 * days and differ only by `range=full`. Our own stamp decides first; else the
 * server's `history_range.requested`, which every full answer carries and no
 * other answer does. Its absence never proves a full parent: such a body is
 * only ever an hours-window answer (a server that ignores the option serves
 * exactly that window), so it can parent the hours-only request alone. */
export function historyAnswersRequest(
  history: FuturesHistoryResponse | undefined, marketId: number, hours: number, range: HistoryRangeRequest | undefined,
): history is FuturesHistoryResponse {
  if (history?.market_id !== marketId || history.hours !== hours) return false;
  const own = requestedRanges.get(history);
  if (own !== undefined) return own === (range ?? null);
  return servedFullRange(history) === (range === FULL_HISTORY_RANGE);
}

/** Keep an already observed history tail when a delayed read regresses it.
 * All points remain actual served observations; invalidations add no points. */
export function reconcileFuturesHistory(held: FuturesHistoryResponse | undefined, incoming: FuturesHistoryResponse, market?: FuturesMarketDetailResponse): FuturesHistoryResponse {
  if (!held || held.market_id !== incoming.market_id || held.hours !== incoming.hours) return incoming;
  const old = new Map(held.outcomes.map(row => [row.outcome_id, row]));
  return { ...incoming, outcomes: incoming.outcomes.map(row => {
    const prior = old.get(row.outcome_id);
    if (!prior) return row;
    const tail = (history: typeof row.history) => history.reduce<typeof row.history[number] | undefined>((latest, point) =>
      (instant(point.timestamp) ?? -Infinity) >= (instant(latest?.timestamp) ?? -Infinity) ? point : latest, undefined);
    const a = tail(prior.history), b = tail(row.history);
    const verdict = market && futuresDetailSettled(market) ? market.outcomes.find(outcome => outcome.id === row.outcome_id)?.is_winner : null;
    const finalTail = verdict != null && b?.probability === (verdict ? 1 : 0);
    if (a && (!b || (instant(b.timestamp) ?? -Infinity) < (instant(a.timestamp) ?? -Infinity) ||
      (instant(b.timestamp) === instant(a.timestamp) && b.bookmaker === a.bookmaker && b.probability !== a.probability && !finalTail))) return prior;
    return row;
  }) };
}

export const FUTURES_REFRESH_INTERVAL_MS = 2_000;

/** One inflight authoritative read plus one trailing read, paced on dispatch.
 * Failed final reads remain owed even if the wire keeps sending heartbeats. */
export function createFuturesReadScheduler(options: {
  now: () => number;
  read: (signal: AbortSignal, current: () => boolean) => Promise<void>;
}) {
  let stopped = false, visible = true, pending = false, running = false;
  let eligibleAt = 0, fallbackAt = options.now() + 60_000;
  let abort: AbortController | undefined;
  const pump = () => {
    if (stopped || !visible || running || !pending || options.now() < eligibleAt) return;
    pending = false; running = true;
    eligibleAt = options.now() + FUTURES_REFRESH_INTERVAL_MS;
    fallbackAt = options.now() + 60_000;
    const request = new AbortController(); abort = request;
    const current = () => !stopped && visible && abort === request && !request.signal.aborted;
    void options.read(request.signal, current).catch((error: ApiError) => {
      if (!current()) return;
      const retry = error.status === 429 && Number.isFinite(error.retryAfterMs) && error.retryAfterMs! > 0 ? error.retryAfterMs! : 60_000;
      eligibleAt = Math.max(eligibleAt, options.now() + retry);
      pending = true;
    }).finally(() => {
      if (abort !== request) return;
      running = false;
      if (current()) pump();
    });
  };
  return {
    request() { pending = true; pump(); },
    tick() { if (options.now() >= fallbackAt) pending = true; pump(); },
    setVisible(next: boolean) {
      if (visible === next) return;
      visible = next;
      if (!next) { abort?.abort(); abort = undefined; running = false; }
      else { pending = true; pump(); }
    },
    stop() { stopped = true; abort?.abort(); abort = undefined; },
  };
}
