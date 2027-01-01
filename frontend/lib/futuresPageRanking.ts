/**
 * What a futures page puts first.
 *
 * The standings are ordered by probability, so a contender that jumped from
 * sixth stays sixth and the day's news sits below three rows that did not move.
 * The games of the week were ordered by start time, so the favorite's game could
 * come twelfth. Two pure answers live here:
 *
 *   `pickBiggestMoves`   who moved most, for the strip above the standings;
 *   `gamesOnThisBoard`   the week's games, the ones that decide most first.
 *
 * Neither changes the order or the numbers of the standings themselves.
 */
import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";
import { hasCurrentPrice, isGenericOutcomeLabel } from "@/lib/futuresDetailDisplay";
import { heroValueIsSourceOwn } from "@/lib/verifiedTitleDetail";
import type {
  FuturesHistoryResponse,
  FuturesMarketDetailResponse,
  FuturesOutcome,
  RelatedEvent,
} from "@/lib/types";

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;

/** 0.35 - 0.3 is 0.04999999999999999, and it is five points. */
const EPSILON = 1e-9;

/* ── The biggest move ──────────────────────────────────────────────────── */

/** Five percentage points. Less than this is not worth a line above the board. */
const BIG_MOVE = 0.05;
const isBig = (change: number) => Math.abs(change) >= BIG_MOVE - EPSILON;
/** How far apart two readings of one number may be: room for a price that
 *  arrived a moment before its chart did, and far less than the gap between two
 *  ways of scaling one field. */
const SAME_NUMBER = 0.03;

export type MoveWindow = "day" | "week";

const WINDOW_MS: Record<MoveWindow, number> = { day: DAY_MS, week: 7 * DAY_MS };

export interface BoardMover {
  id: number;
  name: string;
  /** The number the contender's row prints. */
  probability: number;
  /** Signed, as a probability: 0.14 is up 14 points. */
  change: number;
}

export interface BiggestMoves {
  /** One window for the whole strip. The week is read only when the day is flat. */
  window: MoveWindow;
  movers: BoardMover[];
}

interface Reading {
  ms: number;
  probability: number;
}

function readingsByOutcome(
  history: FuturesHistoryResponse | null | undefined,
): Map<number, Reading[]> {
  const lines = new Map<number, Reading[]>();
  for (const line of history?.outcomes ?? []) {
    const readings = line.history
      .map((point) => ({ ms: Date.parse(point.timestamp), probability: point.probability }))
      .filter((r): r is Reading => Number.isFinite(r.ms) && hasCurrentPrice(r))
      .sort((a, b) => a.ms - b.ms);
    if (readings.length > 0) lines.set(line.outcome_id, readings);
  }
  return lines;
}

const lastOf = (readings: readonly Reading[]): Reading | undefined => readings[readings.length - 1];

/**
 * The reading a window starts from: the last one taken at least that long ago,
 * and no more than twice as long. A chart that opens on the week begins inside
 * it, so the week may also start at the line's first reading, taken within a day.
 *
 * One reading that jumps away and straight back is not where the number stood,
 * unless the number has only now come back, which is the news.
 */
function windowStart(readings: readonly Reading[], window: MoveWindow, now: number): Reading | null {
  const edge = now - WINDOW_MS[window];
  const at = readings.filter((r) => r.ms <= edge).length - 1;
  if (at < 0) {
    const first = readings[0];
    return window === "week" && first && first.ms <= edge + DAY_MS ? first : null;
  }
  const [before, start, after] = [readings[at - 1], readings[at], readings[at + 1]];
  if (start.ms < edge - WINDOW_MS[window]) return null;
  const apart = (one: Reading, other: Reading) =>
    Math.abs(one.probability - other.probability) > SAME_NUMBER + EPSILON;
  const cameBack =
    before !== undefined &&
    readings.length > at + 2 &&
    apart(start, before) &&
    apart(start, after) &&
    !apart(before, after);
  return cameBack ? { ms: start.ms, probability: before.probability } : start;
}

/** May this row be named at all: open, priced now, and by more than an asking price. */
function canBeNamed(row: FuturesOutcome): boolean {
  return (
    hasCurrentPrice(row) &&
    !row.probability_bound &&
    row.kalshi_no_bid !== true &&
    row.is_out !== true &&
    outcomeRowVerdict(row, false) === null &&
    !isGenericOutcomeLabel(row.name)
  );
}

/**
 * The one or two contenders that moved most, or null when nobody moved five
 * points, the board is not open, or the move cannot be dated.
 *
 * The day comes from the server's own change when the row also says that its
 * price moved in the last 24 hours, so the strip and the "Last move" column say
 * the same thing. Most rows have no such change, and then both the day and the
 * week are read from the history the chart has already loaded. A reading counts
 * only when it can carry the claim:
 *
 *   - it is this row's own number. On a combined page a row made of several
 *     sources never borrows one source's past (`lib/verifiedTitleDetail`);
 *   - it is not an opening number: nothing from the board's first day, and not
 *     the first reading of a contender that joined the board after the rest;
 *   - on a board with one winner, the rest of the field did not move the same
 *     way. When every number shrinks together, the scale moved, not the
 *     contenders, so that part of the move is not counted.
 */
export function pickBiggestMoves({
  market,
  outcomes,
  history,
  now: clock,
}: {
  market: FuturesMarketDetailResponse;
  /** The page's own rows, as the standings read them. */
  outcomes: readonly FuturesOutcome[];
  /** The history of the range the page opened on. */
  history?: FuturesHistoryResponse | null;
  now: number;
}): BiggestMoves | null {
  if (market.status !== "open") return null;
  const rows = outcomes.filter(canBeNamed);
  // With one contender there is nothing for its move to be bigger than.
  if (rows.length < 2) return null;

  const lines = readingsByOutcome(history);
  const ends = [...lines.values()].map((readings) => readings[readings.length - 1].ms);
  // A browser clock can run slow. It is never earlier than a reading we hold.
  const now = Math.max(clock, ...ends);
  const boardStart = Math.min(...[...lines.values()].map((readings) => readings[0].ms));
  const settledIn = Date.parse(market.created_at ?? "") + DAY_MS;
  const isOneWinner = market.mutually_exclusive !== false;
  const historyIsCombined = history?.history_basis?.kind === "combined";

  /** Is a move of `change` since `start` still one of five points without the
   *  part that the rest of the field made too? */
  const isItsOwn = (id: number, start: Reading, change: number): boolean => {
    let then = 0;
    let since = 0;
    for (const [other, readings] of lines) {
      const standing = lastOf(readings.filter((r) => r.ms <= start.ms + HOUR_MS));
      if (other === id || !standing) continue;
      then += standing.probability;
      since += (lastOf(readings) as Reading).probability;
    }
    if (then <= 0) return false;
    const shared = start.probability * (since / then - 1);
    return (change - shared) * Math.sign(change) >= BIG_MOVE - EPSILON;
  };

  const chartedMove = (row: FuturesOutcome, window: MoveWindow): number | null => {
    if (!historyIsCombined && !heroValueIsSourceOwn(market, row)) return null;
    const readings = (lines.get(row.id) ?? []).filter(
      (reading, i) => reading.ms >= settledIn && !(i === 0 && reading.ms > boardStart + HOUR_MS),
    );
    const start = windowStart(readings, window, now);
    const end = lastOf(readings);
    if (!start || !end) return null;
    if (Math.abs((row.probability as number) - end.probability) > SAME_NUMBER + EPSILON) return null;
    const change = end.probability - start.probability;
    // Only a big move is worth reading every other line for.
    return isBig(change) && (!isOneWinner || isItsOwn(row.id, start, change)) ? change : null;
  };

  /** The server's change is the gap between two readings. It counts as the day's
   *  when the price itself last moved in the last 24 hours, and when those 24
   *  hours began after the board's first day. */
  const servedDay = (row: FuturesOutcome): number | null =>
    typeof row.probability_change_24h === "number" &&
    Date.parse(row.price_changed_at ?? "") >= now - DAY_MS &&
    now - DAY_MS >= settledIn
      ? row.probability_change_24h
      : null;

  const moveOf = (row: FuturesOutcome, window: MoveWindow): number | null =>
    (window === "day" ? servedDay(row) : null) ?? chartedMove(row, window);

  // On a one-winner board of two, one side's move is the other's upside down.
  const most = isOneWinner && rows.length === 2 ? 1 : 2;
  const size = (mover: BoardMover) => Math.round(Math.abs(mover.change) * 1e6);
  for (const window of ["day", "week"] as const) {
    const movers = rows
      .map((row) => ({
        id: row.id,
        name: row.name,
        probability: row.probability as number,
        change: moveOf(row, window) ?? 0,
      }))
      .filter((mover) => isBig(mover.change))
      .sort((a, b) => size(b) - size(a) || b.probability - a.probability || a.id - b.id)
      .slice(0, most);
    if (movers.length > 0) return { window, movers };
  }
  return null;
}

/* ── Games This Week ───────────────────────────────────────────────────── */

/** The front of a board: a game between two of these gets the bonus. */
const TOP_CONTENDERS = 6;
const TOP_PAIR_BONUS = 1.5;

/** A row of the standings, as the page prints it. */
export interface BoardRow {
  id: number;
  probability: number | null;
  /** The whole percentage the row prints, when the page decided one. */
  rendered?: number | null;
}

/**
 * The week's games for THIS board: the ones that decide most first, each side
 * with the number its own row in the standings prints.
 *
 * A game is worth the sum of its contenders' probabilities on this board, and
 * half as much again when both are in the board's top six. Worth is compared in
 * whole percentages, so games a reader cannot tell apart go by start time.
 * Finished and unreported games stay at the end, in the order served. The server
 * ranks the week by the same rule before it cuts the list, and both answer
 * `contracts/futures_page_ranking.json`.
 *
 * `ranked` is whether the order means something. It is false with fewer than two
 * games to put in order, and on an answer from an older server, which does not
 * say which games are undecided, so its games stay in the order served.
 */
export function gamesOnThisBoard(
  events: readonly RelatedEvent[],
  rows: readonly BoardRow[],
): { events: RelatedEvent[]; ranked: boolean } {
  const rowById = new Map(rows.map((row) => [row.id, row]));
  const prices = rows.map((row) => row.probability ?? 0).filter((p) => p > 0);
  const isTopContender = (p: number) =>
    p > 0 && prices.filter((other) => other > p).length < TOP_CONTENDERS;

  const games = events.map((event) => ({
    ...event,
    linked_teams: event.linked_teams.map((side) => {
      const row = side.outcome_id === undefined ? undefined : rowById.get(side.outcome_id);
      return row
        ? { ...side, probability: row.probability, rendered_percent: row.rendered ?? null }
        : side;
    }),
  }));
  const worth = (game: RelatedEvent): number => {
    const sides = game.linked_teams.map((side) => rowById.get(side.outcome_id ?? NaN)?.probability ?? 0);
    const sum = sides.reduce((total, p) => total + p, 0);
    const bonus = sides.length === 2 && sides.every(isTopContender) ? TOP_PAIR_BONUS : 1;
    return Math.floor(sum * bonus * 100 + 0.5 + EPSILON);
  };
  const undecided = games
    .filter((game) => game.undecided)
    .map((game) => ({ game, worth: worth(game), starts: Date.parse(game.commence_time) }))
    .sort((a, b) => b.worth - a.worth || a.starts - b.starts || a.game.event_id - b.game.event_id)
    .map(({ game }) => game);
  return {
    events: [...undecided, ...games.filter((game) => !game.undecided)],
    ranked: undecided.length > 1,
  };
}
