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
import { resolveShape, SHAPE_DUEL, SHAPE_UNSHAPED } from "@/lib/marketShape";
import { renderedPercent } from "@/lib/renderedPercent";
import { heroValueIsSourceOwn } from "@/lib/verifiedTitleDetail";
import type {
  FuturesHistoryResponse,
  FuturesMarketDetailResponse,
  FuturesOutcome,
  RelatedEvent,
} from "@/lib/types";

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;

/** 0.43 - 0.4 is 0.02999999999999997 and 0.33 - 0.3 is 0.030000000000000027. */
const EPSILON = 1e-9;

/* ── The biggest move ──────────────────────────────────────────────────── */

/** Five points between two whole percentages. Less than this is not worth a line
 *  above the board. */
const BIG_MOVE = 5;
/** How far from its row's number a line may end and still be that row's line: room
 *  for a price that arrived a moment before its chart did, and far less than the
 *  gap between two ways of scaling one field. */
const SAME_NUMBER = 0.03;

export type MoveWindow = "day" | "week";

const WINDOW_MS: Record<MoveWindow, number> = { day: DAY_MS, week: 7 * DAY_MS };

export interface BoardMover {
  id: number;
  name: string;
  /** What the contender's row reads now, and the whole percentage it prints. */
  probability: number;
  percent: number;
  /** Signed whole points: up or down from the whole percentage the contender stood
   *  at when the window opened, which is therefore always `percent - points`. */
  points: number;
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
 * Where a line stood when the window opened: its last reading at or before that
 * moment. A later reading is already part of what happened inside the window. One
 * that was a whole window old by then does not say where the number stood.
 */
function readingAtCutoff(readings: readonly Reading[], window: MoveWindow, now: number): Reading | null {
  const cutoff = now - WINDOW_MS[window];
  const standing = lastOf(readings.filter((r) => r.ms <= cutoff));
  return standing && standing.ms >= cutoff - WINDOW_MS[window] ? standing : null;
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
 * Every move is the difference between two numbers as the page prints them: the
 * whole percentage the row shows now, less the one it stood at when the window
 * opened. So where it was, how far it went and where it is always add up.
 *
 * Where it stood is read from the history the chart has already loaded. It is not
 * read from the server's own 24-hour change, which starts from the first price
 * seen AFTER the window opened and can point the other way. A reading counts only
 * when it can carry the claim:
 *
 *   - it is this row's own number. The line ends where the row reads, and on a
 *     combined page a row made of several sources never borrows one source's past
 *     (`lib/verifiedTitleDetail`);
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
  printedPercent,
  now: clock,
}: {
  market: FuturesMarketDetailResponse;
  /** The page's own rows, as the standings read them. */
  outcomes: readonly FuturesOutcome[];
  /** The history of the range the page opened on. */
  history?: FuturesHistoryResponse | null;
  /** The whole percentage a row of the standings prints, by outcome id, where the
   *  page decides it for the board as a whole. */
  printedPercent?: (outcomeId: number) => number | null | undefined;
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
  const isCharted = (row: FuturesOutcome) => historyIsCombined || heroValueIsSourceOwn(market, row);
  const chartedNow = new Map(
    outcomes.filter((row) => hasCurrentPrice(row) && isCharted(row)).map((row) => [row.id, row.probability as number]),
  );

  /** Is a move of `points` from `start` still one of five points without the part
   *  that the rest of the field made too, over the same window? */
  const isItsOwn = (id: number, window: MoveWindow, start: Reading, points: number): boolean => {
    let then = 0;
    let since = 0;
    for (const [other, readings] of lines) {
      const standing = readingAtCutoff(readings, window, now);
      if (other === id || !standing) continue;
      then += standing.probability;
      since += chartedNow.get(other) ?? (lastOf(readings) as Reading).probability;
    }
    if (then <= 0) return false;
    const shared = 100 * start.probability * (since / then - 1);
    return (points - shared) * Math.sign(points) >= BIG_MOVE - EPSILON;
  };

  const startOf = (row: FuturesOutcome, window: MoveWindow): Reading | null => {
    if (!isCharted(row)) return null;
    const readings = (lines.get(row.id) ?? []).filter(
      (reading, i) => reading.ms >= settledIn && !(i === 0 && reading.ms > boardStart + HOUR_MS),
    );
    const end = lastOf(readings);
    return end && Math.abs((row.probability as number) - end.probability) <= SAME_NUMBER + EPSILON
      ? readingAtCutoff(readings, window, now)
      : null;
  };

  const percentOf = (row: FuturesOutcome) =>
    printedPercent?.(row.id) ?? (renderedPercent(row.probability) as number);

  const pointsIn = (row: FuturesOutcome, window: MoveWindow): number => {
    const start = startOf(row, window);
    if (!start) return 0;
    const points = percentOf(row) - (renderedPercent(start.probability) as number);
    // Only a big move is worth reading every other line for.
    if (Math.abs(points) < BIG_MOVE || !isOneWinner) return points;
    return isItsOwn(row.id, window, start, points) ? points : 0;
  };

  // On a one-winner board of two, one side's move is the other's upside down.
  const most = isOneWinner && rows.length === 2 ? 1 : 2;
  for (const window of ["day", "week"] as const) {
    const movers = rows
      .map((row) => ({
        id: row.id,
        name: row.name,
        probability: row.probability as number,
        percent: percentOf(row),
        points: pointsIn(row, window),
      }))
      .filter((mover) => Math.abs(mover.points) >= BIG_MOVE)
      .sort((a, b) => Math.abs(b.points) - Math.abs(a.points) || b.probability - a.probability || a.id - b.id)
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
 * Is this board one contest between two named sides? Its stored shape says so, and
 * while the server has not worked one out, the two names do.
 */
export function isOneContest({
  market_type,
  outcomes,
}: Pick<FuturesMarketDetailResponse, "market_type" | "outcomes">): boolean {
  const shape = resolveShape({
    market_type: market_type === SHAPE_UNSHAPED ? null : market_type,
    outcomeNames: outcomes.map((outcome) => outcome.name),
  });
  return shape === SHAPE_DUEL;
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
 * The two numbers of a board that is one contest are the price of that contest
 * (#2553), so they say nothing about another game and its games go by start time.
 *
 * `ranked` is whether the order means something. It is false with fewer than two
 * games to put in order, on one contest's board, and on an answer from an older
 * server, which does not say which games are undecided, so its games stay in the
 * order served.
 */
export function gamesOnThisBoard(
  events: readonly RelatedEvent[],
  rows: readonly BoardRow[],
  { oneContest = false }: { oneContest?: boolean } = {},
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
    if (oneContest) return 0;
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
    ranked: !oneContest && undecided.length > 1,
  };
}
