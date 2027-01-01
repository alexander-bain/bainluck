/**
 * What matters first on a futures page: the contender that moved most, and the
 * games of the week whose contenders count for most on this board.
 *
 * Every name, board and price is made up. The clock is pinned to NOW.
 */
import * as fs from "fs";
import * as path from "path";
import { gamesOnThisBoard, pickBiggestMoves } from "@/lib/futuresPageRanking";
import type {
  FuturesHistoryResponse,
  FuturesMarketDetailResponse,
  FuturesOutcome,
  RelatedEvent,
} from "@/lib/types";

const HOUR = 3_600_000;
const NOW = Date.parse("2026-03-20T12:00:00Z");
const hoursAgo = (hours: number) => new Date(NOW - hours * HOUR).toISOString();

const row = (
  id: number,
  probability: number | null,
  extra: Partial<FuturesOutcome> & { kalshi_no_bid?: boolean | null } = {},
): FuturesOutcome => ({
  id,
  name: `Contender ${id}`,
  probability,
  american_odds: null,
  rank: id,
  rank_change_24h: null,
  probability_change_24h: null,
  movement: null,
  opening_probability: null,
  opening_american_odds: null,
  is_winner: false,
  resolution_source: null,
  last_updated: hoursAgo(0.5),
  ...extra,
});

/** What the server sends for a price that moved: how far in its dated day, and when it last did. */
const served = (change: number, hours = 3): Partial<FuturesOutcome> => ({
  probability_change_24h: change,
  price_changed_at: hoursAgo(hours),
});

const board = (
  outcomes: FuturesOutcome[],
  extra: Partial<FuturesMarketDetailResponse> = {},
): FuturesMarketDetailResponse =>
  ({
    id: 71001,
    name: "Harbor League: 2026 Champion",
    status: "open",
    source: "kalshi",
    market_type: "field",
    mutually_exclusive: true,
    created_at: "2025-11-01T00:00:00Z",
    outcomes,
    ...extra,
  }) as FuturesMarketDetailResponse;

/** One charted line: `[hours ago, probability]`, in any order. */
type Line = readonly [id: number, readings: readonly (readonly [number, number | null])[]];
const history = (
  lines: readonly Line[],
  extra: Partial<FuturesHistoryResponse> = {},
): FuturesHistoryResponse =>
  ({
    market_id: 71001,
    market_name: "Harbor League: 2026 Champion",
    hours: 168,
    outcomes: lines.map(([id, readings]) => ({
      outcome_id: id,
      name: `Contender ${id}`,
      history: readings.map(([hours, probability]) => ({
        timestamp: hoursAgo(hours),
        probability,
        american_odds: null,
        bookmaker: "consensus",
      })),
    })),
    ...extra,
  }) as FuturesHistoryResponse;

const pick = (market: FuturesMarketDetailResponse, loaded?: FuturesHistoryResponse | null) =>
  pickBiggestMoves({ market, outcomes: market.outcomes, history: loaded, now: NOW });

const named = (...args: Parameters<typeof pick>) => {
  const picked = pick(...args);
  return picked && { window: picked.window, movers: picked.movers.map((m) => [m.id, Math.round(m.change * 1000) / 10]) };
};

/** Six contenders. The sixth rose 14 points in a day, and the field behind it gave way. */
const SURGE_ROWS = [row(1, 0.24), row(2, 0.2), row(3, 0.16), row(4, 0.09), row(5, 0.08), row(6, 0.19)];
const SURGE_LINES: Line[] = [
  [1, [[168, 0.25], [30, 0.25], [1, 0.24]]],
  [2, [[168, 0.21], [30, 0.21], [1, 0.2]]],
  [3, [[168, 0.17], [30, 0.17], [1, 0.16]]],
  [4, [[168, 0.15], [30, 0.15], [1, 0.09]]],
  [5, [[168, 0.13], [30, 0.13], [1, 0.08]]],
  [6, [[168, 0.05], [30, 0.05], [1, 0.19]]],
];

describe("the biggest move on a board", () => {
  it("names the sixth choice when it rose 14 points in a day while the leaders sat still", () => {
    expect(named(board(SURGE_ROWS), history(SURGE_LINES))).toEqual({
      window: "day",
      movers: [[6, 14], [4, -6]],
    });
  });

  it("carries the row's own name and current probability", () => {
    expect(pick(board(SURGE_ROWS), history(SURGE_LINES))?.movers[0]).toEqual({
      id: 6, name: "Contender 6", probability: 0.19, change: expect.closeTo(0.14, 9),
    });
  });

  it("names two at most, the larger move first", () => {
    const rows = [row(1, 0.2), row(2, 0.3), row(3, 0.3), row(4, 0.2)];
    const lines: Line[] = [
      [1, [[168, 0.3], [30, 0.3], [1, 0.2]]],
      [2, [[168, 0.24], [30, 0.24], [1, 0.3]]],
      [3, [[168, 0.16], [30, 0.16], [1, 0.3]]],
      [4, [[168, 0.3], [30, 0.3], [1, 0.2]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "day", movers: [[3, 14], [1, -10]] });
  });

  it("breaks a tie in size by the likelier contender, then by id", () => {
    const rows = [row(1, 0.1), row(2, 0.4), row(3, 0.4), row(4, 0.1)];
    const lines: Line[] = [
      [1, [[168, 0.2], [30, 0.2], [1, 0.1]]],
      [2, [[168, 0.3], [30, 0.3], [1, 0.4]]],
      [3, [[168, 0.3], [30, 0.3], [1, 0.4]]],
      [4, [[168, 0.2], [30, 0.2], [1, 0.1]]],
    ];
    expect(named(board(rows), history(lines))?.movers).toEqual([[2, 10], [3, 10]]);
  });

  it("names one contender when only one moved five points", () => {
    const rows = [row(1, 0.4), row(2, 0.31), row(3, 0.29)];
    const lines: Line[] = [
      [1, [[168, 0.32], [30, 0.32], [1, 0.4]]],
      [2, [[168, 0.35], [30, 0.35], [1, 0.31]]],
      [3, [[168, 0.33], [30, 0.33], [1, 0.29]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "day", movers: [[1, 8]] });
  });

  it.each([
    // 0.35 - 0.3 is 0.04999999999999999 in the browser, and it is five points.
    ["exactly five points counts", 0.3, 0.35, [[1, 5]]],
    ["exactly five points down counts", 0.35, 0.3, [[1, -5]]],
    ["just under five does not", 0.3, 0.349, null],
  ])("%s", (_name, then, now, movers) => {
    const rows = [row(1, now), row(2, 0.3), row(3, 0.2)];
    const lines: Line[] = [
      [1, [[168, then], [30, then], [1, now]]],
      [2, [[168, 0.3], [30, 0.3], [1, 0.3]]],
      [3, [[168, 0.2], [30, 0.2], [1, 0.2]]],
    ];
    const independent = board(rows, { mutually_exclusive: false });
    expect(named(independent, history(lines))?.movers ?? null).toEqual(movers);
  });

  it("names one side of a two-way board, never both", () => {
    const rows = [row(1, 0.62), row(2, 0.38)];
    const lines: Line[] = [
      [1, [[168, 0.5], [30, 0.5], [1, 0.62]]],
      [2, [[168, 0.5], [30, 0.5], [1, 0.38]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "day", movers: [[1, 12]] });
  });

  it("names both rows of a two-row board when neither is the other upside down", () => {
    const rows = [row(1, 0.62), row(2, 0.5)];
    const lines: Line[] = [
      [1, [[168, 0.5], [30, 0.5], [1, 0.62]]],
      [2, [[168, 0.4], [30, 0.4], [1, 0.5]]],
    ];
    const independent = board(rows, { mutually_exclusive: false });
    expect(named(independent, history(lines))).toEqual({ window: "day", movers: [[1, 12], [2, 10]] });
  });
});

describe("the day, and the week only when the day is flat", () => {
  const rows = [row(1, 0.4), row(2, 0.35), row(3, 0.25)];

  it("reads the week when nobody moved five points in the day", () => {
    const lines: Line[] = [
      [1, [[168, 0.31], [30, 0.39], [1, 0.4]]],
      [2, [[168, 0.39], [30, 0.36], [1, 0.35]]],
      [3, [[168, 0.3], [30, 0.25], [1, 0.25]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "week", movers: [[1, 9], [3, -5]] });
  });

  it("stays with the day when somebody moved in it, however large the week was for others", () => {
    const lines: Line[] = [
      [1, [[168, 0.34], [30, 0.34], [1, 0.4]]],
      [2, [[168, 0.55], [30, 0.37], [1, 0.35]]],
      [3, [[168, 0.11], [30, 0.29], [1, 0.25]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "day", movers: [[1, 6]] });
  });

  it("says nothing when neither the day nor the week reached five points", () => {
    const lines: Line[] = [
      [1, [[168, 0.37], [30, 0.38], [1, 0.4]]],
      [2, [[168, 0.37], [30, 0.37], [1, 0.35]]],
      [3, [[168, 0.26], [30, 0.25], [1, 0.25]]],
    ];
    expect(pick(board(rows), history(lines))).toBeNull();
  });

  it("uses a reading from before the week when the board's history has one", () => {
    const lines: Line[] = [
      [1, [[400, 0.2], [190, 0.3], [100, 0.38], [1, 0.4]]],
      [2, [[400, 0.45], [190, 0.4], [100, 0.37], [1, 0.35]]],
      [3, [[400, 0.35], [190, 0.3], [100, 0.25], [1, 0.25]]],
    ];
    expect(named(board(rows), history(lines, { hours: 720 }))).toEqual({
      window: "week", movers: [[1, 10], [2, -5]],
    });
  });

  it.each([
    ["is read from a first reading just under a day inside it", 145, { window: "week", movers: [[1, 10], [3, -6]] }],
    ["is not read from a first reading more than a day inside it", 143, null],
  ])("the week %s", (_name, first, expected) => {
    const lines: Line[] = [
      [1, [[first, 0.3], [30, 0.39], [1, 0.4]]],
      [2, [[first, 0.39], [30, 0.35], [1, 0.35]]],
      [3, [[first, 0.31], [30, 0.26], [1, 0.25]]],
    ];
    expect(named(board(rows), history(lines))).toEqual(expected);
  });

  it("says nothing when the history does not reach back a whole day", () => {
    const lines: Line[] = [
      [1, [[20, 0.3], [1, 0.4]]],
      [2, [[20, 0.4], [1, 0.35]]],
      [3, [[20, 0.3], [1, 0.25]]],
    ];
    expect(pick(board(rows), history(lines, { hours: 24 }))).toBeNull();
  });

  it("finds no day's move in a board last read three days ago, and still reads its week", () => {
    const lines: Line[] = [
      [1, [[168, 0.31], [72, 0.4]]],
      [2, [[168, 0.4], [72, 0.35]]],
      [3, [[168, 0.29], [72, 0.25]]],
    ];
    expect(named(board(rows), history(lines))?.window).toBe("week");
  });
});

describe("the server's own dated day", () => {
  it("is used as served, and wins over the chart's readings", () => {
    const rows = [row(1, 0.4, served(0.07)), row(2, 0.35), row(3, 0.25)];
    const lines: Line[] = [
      [1, [[168, 0.3], [30, 0.3], [1, 0.4]]],
      [2, [[168, 0.4], [30, 0.37], [1, 0.35]]],
      [3, [[168, 0.3], [30, 0.27], [1, 0.25]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "day", movers: [[1, 7]] });
  });

  it("needs no history at all", () => {
    const rows = [row(1, 0.4, served(-0.08)), row(2, 0.35)];
    expect(named(board([...rows, row(3, 0.25)]), null)).toEqual({ window: "day", movers: [[1, -8]] });
  });

  it("is an answer when it says the day was flat", () => {
    const rows = [row(1, 0.4, served(0)), row(2, 0.35), row(3, 0.25)];
    const lines: Line[] = [
      [1, [[168, 0.4], [30, 0.33], [1, 0.4]]],
      [2, [[168, 0.36], [30, 0.39], [1, 0.35]]],
      [3, [[168, 0.25], [30, 0.29], [1, 0.25]]],
    ];
    expect(pick(board(rows), history(lines))).toBeNull();
  });

  it.each([
    ["a day ago to the minute", 24],
    ["a moment ahead of this browser's clock", -0.05],
  ])("counts when the price last moved %s", (_when, hours) => {
    const rows = [row(1, 0.4, served(0.07, hours)), row(2, 0.35), row(3, 0.25)];
    expect(named(board(rows), null)).toEqual({ window: "day", movers: [[1, 7]] });
  });

  // The change is the gap between two readings. Only the time the price last
  // moved can say that the gap opened in the last 24 hours.
  it.each([
    ["three days ago", { price_changed_at: hoursAgo(72) }],
    ["a minute more than a day ago", { price_changed_at: hoursAgo(24 + 1 / 60) }],
    ["at a time nobody can read", { price_changed_at: "not a time" }],
    ["at a time the server does not know", { price_changed_at: null }],
    ["at a time an older server does not send", {}],
  ])("is left for the chart when the price last moved %s", (_when, moved) => {
    const rows = [row(1, 0.4, { probability_change_24h: 0.2, ...moved }), row(2, 0.35), row(3, 0.25)];
    expect(pick(board(rows), null)).toBeNull();
    const lines: Line[] = [
      [1, [[168, 0.34], [30, 0.34], [1, 0.4]]],
      [2, [[168, 0.38], [30, 0.38], [1, 0.35]]],
      [3, [[168, 0.28], [30, 0.28], [1, 0.25]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "day", movers: [[1, 6]] });
  });

  it("does not count in a board's first two days, when it can start from an opening number", () => {
    const opened = (hours: number | null) =>
      board([row(1, 0.4, served(0.2)), row(2, 0.35), row(3, 0.25)], {
        created_at: hours === null ? null : hoursAgo(hours),
      });
    expect(pick(opened(47), null)).toBeNull();
    expect(named(opened(48), null)?.movers).toEqual([[1, 20]]);
    expect(pick(opened(null), null)).toBeNull();
  });

  it("is never read as the week's change", () => {
    const rows = [row(1, 0.4, served(0.01)), row(2, 0.35), row(3, 0.25)];
    const lines: Line[] = [
      [1, [[168, 0.31], [30, 0.39], [1, 0.4]]],
      [2, [[168, 0.38], [30, 0.36], [1, 0.35]]],
      [3, [[168, 0.29], [30, 0.25], [1, 0.25]]],
    ];
    expect(named(board(rows), history(lines))).toEqual({ window: "week", movers: [[1, 9]] });
  });
});

describe("who can be named", () => {
  const lines: Line[] = [
    [1, [[168, 0.3], [30, 0.3], [1, 0.3]]],
    [2, [[168, 0.25], [30, 0.25], [1, 0.25]]],
    [3, [[168, 0.1], [30, 0.1], [1, 0.2]]],
  ];
  const withThird = (extra: Parameters<typeof row>[2], probability: number | null = 0.2) =>
    board([row(1, 0.3), row(2, 0.25), row(3, probability, extra)], { mutually_exclusive: false });

  it("names an ordinary open row with a current price", () => {
    expect(named(withThird({}), history(lines))?.movers).toEqual([[3, 10]]);
  });

  it.each([
    ["has no current price", {}, null],
    ["was served without a price at all", { probability: undefined }, 0.2],
    ["prints only an upper limit", { probability_bound: "<1%" }, null],
    ["is marked as an upper limit beside a number", { probability_bound: "<1%" }, 0.2],
    ["is an asking price with no buyer", { kalshi_no_bid: true }, 0.2],
    ["is out of the field", { is_out: true }, 0.2],
    ["has already been settled as the winner", { is_winner: true, resolution_source: "api_settlement" }, 0.2],
    ["is a bare Yes", { name: "Yes" }, 0.2],
    ["has no name", { name: "  " }, 0.2],
  ] as [string, Parameters<typeof row>[2], number | null][])("does not name a row that %s", (_why, extra, probability) => {
    const market = withThird({ ...extra, ...served(0.1) }, probability);
    expect(pick(market, history(lines))).toBeNull();
  });

  it.each(["resolved", "closed", "withdrawn"] as const)("names nobody on a %s board", (status) => {
    expect(pick(board(SURGE_ROWS, { status }), history(SURGE_LINES))).toBeNull();
  });

  it("names nobody when only one contender has a price, because there is nothing to be bigger than", () => {
    const market = board([row(1, 0.6, served(0.2)), row(2, null)]);
    expect(pick(market, null)).toBeNull();
  });
});

describe("which readings count", () => {
  const rows = [row(1, 0.4), row(2, 0.35), row(3, 0.25)];
  const independent = board(rows, { mutually_exclusive: false });
  const still: Line[] = [
    [2, [[168, 0.35], [30, 0.35], [1, 0.35]]],
    [3, [[168, 0.25], [30, 0.25], [1, 0.25]]],
  ];

  it("says nothing without a dated reading to start from", () => {
    expect(pick(independent, null)).toBeNull();
    expect(pick(independent, history([]))).toBeNull();
    expect(pick(independent, history([[1, [[1, 0.4]]], ...still]))).toBeNull();
  });

  it("starts the day at the last reading taken a day ago or more", () => {
    const lines: Line[] = [[1, [[168, 0.4], [60, 0.2], [26, 0.34], [20, 0.1], [1, 0.4]]], ...still];
    expect(named(independent, history(lines))?.movers).toEqual([[1, 6]]);
    const toTheMinute: Line[] = [[1, [[168, 0.4], [24, 0.3], [1, 0.4]]], ...still];
    expect(named(independent, history(toTheMinute))?.movers).toEqual([[1, 10]]);
  });

  it("does not stretch the day to a reading more than two days old", () => {
    const lines: Line[] = [[1, [[168, 0.34], [50, 0.34], [20, 0.4], [1, 0.4]]], ...still];
    expect(named(independent, history(lines))).toEqual({ window: "week", movers: [[1, 6]] });
  });

  it("does not start from one reading that stands apart from the ones on both sides of it", () => {
    const flat = board([row(1, 0.4), row(2, 0.35), row(3, 0.25)]);
    const lines: Line[] = [[1, [[168, 0.4], [36, 0.4], [25, 0.28], [22, 0.4], [1, 0.4]]], ...still];
    expect(pick(flat, history(lines))).toBeNull();
    const held: Line[] = [[1, [[168, 0.4], [36, 0.28], [25, 0.28], [22, 0.4], [1, 0.4]]], ...still];
    expect(named(flat, history(held))?.movers).toEqual([[1, 12]]);
  });

  it.each([
    ["the one before it", [[168, 0.37], [36, 0.37], [25, 0.345], [22, 0.385], [1, 0.4]], 5.5],
    ["the one after it", [[168, 0.37], [36, 0.37], [25, 0.335], [22, 0.36], [1, 0.4]], 6.5],
  ] as [string, Line[1], number][])("does start from a reading that is close to %s", (_name, readings, change) => {
    expect(named(independent, history([[1, readings], ...still]))).toEqual({ window: "day", movers: [[1, change]] });
  });

  it("reads the readings in time order, whatever order they arrive in, and skips the unreadable ones", () => {
    const lines: Line[] = [[1, [[1, 0.4], [2, null], [168, 0.2], [30, 0.3]]], ...still];
    const loaded = history(lines);
    loaded.outcomes[0].history.push({ timestamp: "not a time", probability: 0.99, american_odds: null, bookmaker: "x" });
    expect(named(independent, loaded)?.movers).toEqual([[1, 10]]);
  });

  it("does not count a contender's first reading when it joined the board later than the rest", () => {
    const late: Line[] = [[1, [[30, 0.1], [1, 0.4]]], ...still];
    expect(pick(independent, history(late))).toBeNull();
    const lateAndRead: Line[] = [[1, [[60, 0.05], [30, 0.3], [1, 0.4]]], ...still];
    expect(named(independent, history(lateAndRead))?.movers).toEqual([[1, 10]]);
    // Read in the same round as the others, half an hour behind the first of them.
    const sameRound: Line[] = [[1, [[30, 0.3], [1, 0.4]]], [2, [[30.5, 0.35], [1, 0.35]]], [3, [[30.5, 0.25], [1, 0.25]]]];
    expect(named(independent, history(sameRound))?.movers).toEqual([[1, 10]]);
  });

  it("does not start from a reading taken in the board's first day", () => {
    const lines: Line[] = [
      [1, [[40, 0.99], [30, 0.1], [1, 0.4]]],
      [2, [[40, 0.5], [30, 0.35], [1, 0.35]]],
      [3, [[40, 0.5], [30, 0.25], [1, 0.25]]],
    ];
    const opened = (hours: number | null) =>
      board(rows, { mutually_exclusive: false, created_at: hours === null ? null : hoursAgo(hours) });
    expect(pick(opened(40), history(lines))).toBeNull();
    expect(named(opened(60), history(lines))?.movers).toEqual([[1, 30]]);
    // With no opening time there is nothing to say the first readings are not the opening ones.
    expect(pick(opened(null), history(lines))).toBeNull();
  });

  it("needs the chart to end where the row reads, so a line on another scale is not used", () => {
    const lines: Line[] = [[1, [[168, 0.14], [30, 0.14], [1, 0.25]]], ...still];
    expect(pick(independent, history(lines))).toBeNull();
  });

  it("keeps the move on screen while a new price is ahead of the chart by a point or two", () => {
    const moved = board([row(1, 0.42), row(2, 0.35), row(3, 0.25)], { mutually_exclusive: false });
    const lines: Line[] = [[1, [[168, 0.4], [30, 0.3], [1, 0.4]]], ...still];
    expect(pick(moved, history(lines))?.movers).toEqual([
      { id: 1, name: "Contender 1", probability: 0.42, change: expect.closeTo(0.1, 9) },
    ]);
  });

  it("trusts the newest reading over a browser clock that runs slow", () => {
    const lines: Line[] = [[1, [[168, 0.4], [30, 0.3], [1, 0.4]]], ...still];
    const slow = pickBiggestMoves({
      market: independent, outcomes: independent.outcomes, history: history(lines), now: NOW - 20 * HOUR,
    });
    expect(slow?.movers.map((m) => m.id)).toEqual([1]);
  });
});

describe("a change of scale is not a move", () => {
  const rows = [row(1, 0.3), row(2, 0.24), row(3, 0.18)];
  /** The same board when the field still added up to 1.3 of itself. */
  const rescaled: Line[] = [
    [1, [[168, 0.39], [30, 0.39], [1, 0.3]]],
    [2, [[168, 0.312], [30, 0.312], [1, 0.24]]],
    [3, [[168, 0.234], [30, 0.234], [1, 0.18]]],
  ];

  it("says nothing when every contender on a one-winner board fell by the same share", () => {
    expect(pick(board(rows), history(rescaled))).toBeNull();
  });

  it("says nothing either when the board does not say how many can win", () => {
    expect(pick(board(rows, { mutually_exclusive: undefined }), history(rescaled))).toBeNull();
  });

  it("compares with the others' readings from the same round, up to an hour later", () => {
    const now = board([row(1, 0.4), row(2, 0.35), row(3, 0.25)]);
    const round = (others: number): Line[] => [
      [1, [[30, 0.3], [1, 0.4]]],
      [2, [[others, 0.35], [1, 0.35]]],
      [3, [[others, 0.25], [1, 0.25]]],
    ];
    expect(named(now, history(round(29)))).toEqual({ window: "day", movers: [[1, 10]] });
    expect(pick(now, history(round(28.5)))).toBeNull();
  });

  it("does count the same readings where each contender stands alone", () => {
    expect(named(board(rows, { mutually_exclusive: false }), history(rescaled))?.movers).toEqual([[1, -9], [2, -7.2]]);
  });

  it("says nothing when a small change of scale is what carried the move past five points", () => {
    const lines: Line[] = [
      [1, [[168, 0.55], [30, 0.55], [1, 0.6]]],
      [2, [[168, 0.2], [30, 0.2], [1, 0.212]]],
      [3, [[168, 0.1], [30, 0.1], [1, 0.106]]],
    ];
    expect(pick(board([row(1, 0.6), row(2, 0.212), row(3, 0.106)]), history(lines))).toBeNull();
  });

  it.each([
    ["a long shot", [[1, 0.3, 0.3], [2, 0.2, 0.2], [3, 0.05, 0.19]], [3, 14]],
    ["the favorite", [[1, 0.5, 0.56], [2, 0.2, 0.2], [3, 0.1, 0.1]], [1, 6]],
    ["a favorite that fell", [[1, 0.5, 0.4], [2, 0.2, 0.2], [3, 0.1, 0.1]], [1, -10]],
  ] as [string, [number, number, number][], [number, number]][])(
    "names %s that moved while the rest of the field sat still",
    (_, field, mover) => {
      const now = board(field.map(([id, , end]) => row(id, end)));
      const lines = field.map(([id, start, end]): Line => [id, [[168, start], [30, start], [1, end]]]);
      expect(named(now, history(lines))).toEqual({ window: "day", movers: [mover] });
    },
  );

  it("says nothing when the only charted line on a one-winner board cannot be checked against the rest", () => {
    expect(pick(board(rows), history([[1, [[168, 0.2], [30, 0.2], [1, 0.3]]]]))).toBeNull();
  });
});

describe("whose history a row may use", () => {
  const lines: Line[] = [
    [1, [[168, 0.3], [30, 0.3], [1, 0.4]]],
    [2, [[168, 0.42], [30, 0.42], [1, 0.35]]],
    [3, [[168, 0.28], [30, 0.28], [1, 0.25]]],
  ];
  const combined = (first: string[]) =>
    board(
      [
        row(1, 0.4, { contributing_sources: first }),
        row(2, 0.35, { contributing_sources: ["kalshi", "polymarket"] }),
        row(3, 0.25, { contributing_sources: ["kalshi", "polymarket"] }),
      ],
      { representation: "verified_title" },
    );

  it("does not put one source's past behind a number that several sources make", () => {
    expect(pick(combined(["kalshi", "polymarket"]), history(lines))).toBeNull();
  });

  it("names a row whose number is the charted source's own", () => {
    expect(named(combined(["kalshi"]), history(lines))?.movers).toEqual([[1, 10]]);
  });

  it("does not use another single source's row", () => {
    expect(pick(combined(["polymarket"]), history(lines))).toBeNull();
  });

  it("names any row when the history itself is the combined one", () => {
    const both = history(lines, { history_basis: { kind: "combined", market_id: 71001 } });
    expect(named(combined(["kalshi", "polymarket"]), both)?.movers).toEqual([[1, 10], [2, -7]]);
  });

  it("uses the server's dated day on a combined row, which the server only sends when it stands", () => {
    const market = combined(["kalshi", "polymarket"]);
    Object.assign(market.outcomes[1], served(-0.06));
    expect(named(market, history(lines))?.movers).toEqual([[2, -6]]);
  });
});

/* ── Games This Week ───────────────────────────────────────────────────── */

interface SharedGame { id: number; starts: string; undecided: boolean; contenders: number[] }
interface SharedCase { name: string; board: (number | null)[]; games: SharedGame[]; order: number[] }
const SHARED = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "../../contracts/futures_page_ranking.json"), "utf8"),
) as { cases: SharedCase[] };

const game = (
  id: number,
  contenders: number[],
  extra: Partial<RelatedEvent> = {},
): RelatedEvent => ({
  event_id: id,
  home_team: "Harbor Lanterns",
  away_team: "Ridge Foxes",
  commence_time: "2026-03-22T18:00:00Z",
  status: "scheduled",
  sport: "harbor_league",
  home_score: null,
  away_score: null,
  undecided: true,
  linked_teams: contenders.map((outcomeId, i) => ({
    side: i === 0 ? "home" : "away",
    team_name: `Club ${outcomeId}`,
    outcome_id: outcomeId,
    outcome_name: `Contender ${outcomeId}`,
    probability: 0.5,
    american_odds: null,
    rank: null,
    outcome_is_team: true,
  })),
  ...extra,
});

describe("the order of Games This Week", () => {
  it.each(SHARED.cases.map((c) => [c.name, c] as const))("%s", (_name, shared) => {
    const rows = shared.board.map((probability, i) => ({ id: i + 1, probability }));
    const games = shared.games.map((g) =>
      game(g.id, g.contenders, { commence_time: g.starts, undecided: g.undecided }),
    );
    expect(gamesOnThisBoard(games, rows).events.map((e) => e.event_id)).toEqual(shared.order);
  });

  it("keeps the served order of an older server, which does not say which games are still to be decided", () => {
    const rows = [{ id: 1, probability: 0.4 }, { id: 2, probability: 0.01 }];
    const games = [game(5, [2], { undecided: undefined }), game(6, [1], { undecided: undefined })];
    const list = gamesOnThisBoard(games, rows);
    expect(list.events.map((e) => e.event_id)).toEqual([5, 6]);
    expect(list.ranked).toBe(false);
  });

  it("says it ranked the games only when there were two or more to rank", () => {
    const rows = [{ id: 1, probability: 0.4 }, { id: 2, probability: 0.01 }];
    expect(gamesOnThisBoard([game(5, [2]), game(6, [1])], rows).ranked).toBe(true);
    expect(gamesOnThisBoard([game(5, [2])], rows).ranked).toBe(false);
    expect(gamesOnThisBoard([game(5, [2]), game(6, [1], { undecided: false })], rows).ranked).toBe(false);
    expect(gamesOnThisBoard([], rows).ranked).toBe(false);
  });

  it("leaves the list it was given alone", () => {
    const rows = [{ id: 1, probability: 0.4 }, { id: 2, probability: 0.01 }];
    const games = [game(5, [2]), game(6, [1])];
    const before = JSON.stringify(games);
    gamesOnThisBoard(games, rows);
    expect(JSON.stringify(games)).toBe(before);
  });
});

describe("one number for one contender on one page", () => {
  const rows = [
    { id: 1, probability: 0.111, rendered: 11 },
    { id: 2, probability: 0.135, rendered: 13 },
    { id: 3, probability: null, rendered: null },
  ];
  const sides = (events: RelatedEvent[]) =>
    gamesOnThisBoard(events, rows).events[0].linked_teams.map((t) => [t.probability, t.rendered_percent ?? null]);

  it("gives each side the number its row in the standings prints", () => {
    expect(sides([game(7, [1, 2])])).toEqual([[0.111, 11], [0.135, 13]]);
  });

  it("gives no number to a side whose row prints none", () => {
    expect(sides([game(7, [3])])).toEqual([[null, null]]);
  });

  it("keeps the served number of a side this page has no row for, and of an older answer with no outcome id", () => {
    expect(sides([game(7, [99])])).toEqual([[0.5, null]]);
    const older = game(7, [1]);
    delete older.linked_teams[0].outcome_id;
    expect(sides([older])).toEqual([[0.5, null]]);
  });
});
