/**
 * "Games This Week" on a futures page puts the games that decide the most first.
 *
 * It used to go by start time, so the favorite's game could be twelfth, below
 * games between clubs at 1%. The rule itself is tested in
 * `futuresPageRanking.test.ts`; this file is the section and the page around it.
 * Every name and price here is made up, and the clock is pinned to NOW.
 */
import "./helpers/minimalDom";
import * as fs from "fs";
import * as path from "path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { SWRConfig } from "swr";

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));
jest.mock("@/hooks/useMarketStream", () => ({ useMarketStream: () => {} }));
jest.mock("@/hooks/useFuturesDetailStream", () => ({ useFuturesDetailStream: () => {} }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));
jest.mock("@/components/FuturesChart", () => ({ __esModule: true, FuturesChart: () => null }));

let served: { market: Record<string, unknown>; events: unknown[] };
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesMarket: jest.fn(async () => served.market),
  fetchFuturesHistory: jest.fn(async () => ({ market_id: 888001, hours: 168, outcomes: [] })),
  fetchRelatedEvents: jest.fn(async () => ({ events: served.events })),
}));

import FuturesDetailPage from "../app/futures/[id]/page";
import GamesThisWeek from "@/components/futures/GamesThisWeek";
import type { RelatedEvent } from "@/lib/types";

/** The boards the server and this page have to read the same way. */
const { boards: BOARDS } = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, "../../contracts/futures_page_ranking.json"), "utf8"),
) as { boards: { name: string; market_type: string | null; contenders: string[]; one_contest: boolean }[] };

const NOW = Date.parse("2020-02-15T12:00:00Z");
const MATTER = "The games that matter most here come first.";

const CLUBS = ["Harbor Lanterns", "Ridge Foxes", "Dune Runners", "Pine Otters", "Quarry Bells", "Birch Lake Magpies", "Delta Herons", "Fen Badgers"];
const PRICES = [0.32, 0.21, 0.155, 0.1, 0.09, 0.08, 0.03, 0.01];
const side = (place: number, where: "home" | "away") => ({
  side: where,
  team_name: CLUBS[place - 1],
  outcome_id: place,
  outcome_name: CLUBS[place - 1],
  // The server's own stored number. The page prints its row's instead.
  probability: 0.5,
  american_odds: null,
  rank: place,
  outcome_is_team: true,
});
const game = (id: number, day: number, home: number, away: number, extra: Partial<RelatedEvent> = {}): RelatedEvent =>
  ({
    event_id: id,
    home_team: CLUBS[home - 1],
    away_team: CLUBS[away - 1],
    commence_time: new Date(NOW + day * 86_400_000).toISOString(),
    status: "scheduled",
    sport: "harbor_league",
    home_score: null,
    away_score: null,
    undecided: true,
    linked_teams: [side(home, "home"), side(away, "away")],
    ...extra,
  }) as RelatedEvent;

/** By start time: two long shots first, the favorite against the third choice last. */
const WEEK = [game(501, 1, 7, 8), game(502, 2, 4, 5), game(503, 3, 1, 3)];

const text = (html: string) =>
  html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&lt;/g, "<").replace(/\s+/g, " ");

describe("the section", () => {
  const section = (props: Partial<React.ComponentProps<typeof GamesThisWeek>>) =>
    text(renderToStaticMarkup(<GamesThisWeek events={WEEK} {...props} />));

  it("says the order when the games are in that order, and only then", () => {
    expect(section({ ranked: true })).toContain(`Each team's chance in this market. ${MATTER}`);
    expect(section({})).toContain("Each team's chance in this market.");
    expect(section({})).not.toContain(MATTER);
  });

  it("says it on a field of players too", () => {
    const players = WEEK.map((g) => ({
      ...g,
      linked_teams: g.linked_teams.map((t) => ({ ...t, outcome_is_team: false, outcome_name: `${t.team_name} Captain` })),
    }));
    expect(section({ events: players, ranked: true })).toContain(
      `Each team's leading player in this market. ${MATTER}`,
    );
  });

  it("makes no claim about order or numbers on a two-sided market", () => {
    const html = section({ marketIsDuel: true, ranked: true });
    expect(html).not.toContain(MATTER);
    expect(html).not.toContain("chance");
  });

  it("prints the whole percentage the page decided for a contender", () => {
    const events = [{ ...WEEK[2], linked_teams: [{ ...side(3, "home"), probability: 0.155, rendered_percent: 15 }] }];
    expect(section({ events })).toContain("Dune Runners 15%");
  });
});

type El = HTMLElement & { [k: string]: unknown };
const descendants = (node: El): El[] => [
  node,
  ...Array.from(node.childNodes).flatMap((n) => descendants(n as El)),
];

const market = (extra: Record<string, unknown> = {}) => ({
  id: 888001,
  name: "Harbor League: 2020 Champion",
  status: "open",
  market_type: "field",
  mutually_exclusive: true,
  source: "kalshi",
  created_at: "2019-11-01T00:00:00Z",
  updated_at: "2020-02-15T11:50:00Z",
  outcomes: PRICES.map((probability, i) => ({
    id: i + 1,
    name: CLUBS[i],
    probability,
    rank: i + 1,
    rank_change_24h: null,
    probability_change_24h: null,
    is_winner: false,
    resolution_source: null,
    last_updated: "2020-02-15T11:50:00Z",
  })),
  ...extra,
});

/** Opens the real page and returns its games, in order, and its text. */
async function open(events: RelatedEvent[], page = market()) {
  served = { market: page, events };
  const host = document.createElement("div") as unknown as El;
  const root = createRoot(host as unknown as Element);
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <FuturesDetailPage params={{ id: "888001" }} />
      </SWRConfig>,
    );
    await new Promise<void>((r) => setTimeout(r, 25));
  });
  const rows = descendants(host).filter((n) => String(n["href"] ?? "").startsWith("/events/"));
  const result = {
    order: rows.map((n) => Number(String(n["href"]).split("/").pop())),
    rows: rows.map((n) => n.textContent ?? ""),
    text: host.textContent ?? "",
  };
  await act(async () => root.unmount());
  return result;
}

describe("the page", () => {
  beforeEach(() => {
    jest.useFakeTimers({
      now: NOW,
      doNotFake: [
        "setTimeout", "clearTimeout", "setInterval", "clearInterval", "setImmediate", "clearImmediate",
        "nextTick", "queueMicrotask", "performance", "hrtime",
      ],
    });
  });
  afterEach(() => jest.useRealTimers());

  it("puts the favorite against the third choice above two long shots that play sooner", async () => {
    const { order, text: body } = await open(WEEK);
    expect(order).toEqual([503, 502, 501]);
    expect(body).toContain(MATTER);
  });

  it("gives each side the number its own row in the standings prints", async () => {
    // The server settled 15.5 as 15. Rounded on its own it would read 16%.
    const page = market();
    Object.assign(page.outcomes[2], { rendered_percent: 15 });
    const { rows, text: body } = await open(WEEK, page);
    const standings = body.slice(0, body.indexOf("Games This Week"));
    for (const [club, percent] of [["Harbor Lanterns", "32%"], ["Dune Runners", "15%"]]) {
      expect(standings).toMatch(new RegExp(`${club}(?:Latest)?${percent}`));
      expect(rows[0]).toContain(`${club}${percent}`);
    }
  });

  it("keeps a finished game below the games still to be played", async () => {
    const final = game(504, -0.5, 1, 2, { status: "completed", home_score: 3, away_score: 1, undecided: false });
    const { order } = await open([...WEEK, final]);
    expect(order).toEqual([503, 502, 501, 504]);
  });

  it("leaves an older server's answer in the order it came, and claims nothing about it", async () => {
    const older = WEEK.map(({ undecided: _undecided, ...rest }) => rest as RelatedEvent);
    const { order, text: body } = await open(older);
    expect(order).toEqual([501, 502, 503]);
    expect(body).not.toContain(MATTER);
  });

  // The 20% side plays tomorrow and the 80% favorite the day after. The games arrive
  // favorite first, so the order on the page is the page's own doing.
  it.each(BOARDS.map((b) => [b.name, b] as const))("orders the games of %s", async (_name, board) => {
    const rows = (market().outcomes as Record<string, unknown>[]).slice(0, board.contenders.length);
    const page = market({
      market_type: board.market_type,
      outcomes: rows.map((o, i) => ({ ...o, name: board.contenders[i], probability: [0.8, 0.2, 0.1][i] })),
    });
    const final = game(513, -0.5, 1, 6, { status: "completed", home_score: 3, away_score: 1, undecided: false });
    const { order, text: body } = await open([game(512, 2, 1, 8), game(511, 1, 2, 7), final], page);
    expect(order).toEqual(board.one_contest ? [511, 512, 513] : [512, 511, 513]);
    expect(body.includes(MATTER)).toBe(!board.one_contest);
  });
});
