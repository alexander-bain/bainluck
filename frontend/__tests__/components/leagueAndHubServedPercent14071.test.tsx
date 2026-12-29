/**
 * #14071: a market's card on a league page or a competition hub prints the percents that the
 * market's own page prints.
 *
 * The server shares one hundred out over the answers of a market with one winner, and sends each
 * answer its whole percent. The page prints those. The cards rounded each price again, so a
 * field read 51%, 26%, 15% and 10% on its league's page, two points over one hundred, and 51%,
 * 25%, 14% and 10% on its own. These draw the real cards and pages. Every market is made up,
 * and the percents sent are what the server's own code shares out, unless a test's name says
 * otherwise.
 */
import { JSDOM } from "jsdom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let MARKET: unknown = null;
let HUB: unknown = null;

jest.mock("next/navigation", () => ({
  useParams: () => ({ competition: "harbor" }),
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const name = Array.isArray(key) ? key[0] : key;
    return { data: name === "futures-market" ? MARKET : name === "hub" ? HUB : undefined, error: null, isLoading: false, mutate: () => {} };
  },
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import FuturesDetailPage from "@/app/futures/[id]/page";
import CompetitionHubPage from "@/app/hub/[competition]/page";
import LeagueBinaryBoard from "@/components/LeagueBinaryBoard";
import LeagueMarketSection from "@/components/LeagueMarketSection";
import type { LeagueMarket } from "@/lib/api";
import type { DiscoverPriceCards } from "@/lib/discover/priceRefresh";
import { partitionLeagueMarkets } from "@/lib/leagueCards";
import {
  adoptLeagueMarketCards,
  overlayLeagueMarketPreview,
  patchLeagueMarketFromBook,
} from "@/lib/leaguePriceStream";

type Answer = {
  id: number;
  name: string;
  probability: number | null;
  rendered_percent?: number | null;
  settled?: boolean;
  is_winner?: boolean | null;
};
type Said = Record<string, string>;

const SEEN = "2097-03-01T10:00:00+00:00";
const NOW = Date.parse("2097-03-01T10:01:00Z");
const NAME = "Harbor League champion";

/** A made-up market as a league page and a hub receive it. */
const market = (answers: Answer[], name = NAME) =>
  ({
    id: 2120,
    name,
    source: "kalshi",
    external_id: "MADE-UP",
    market_tier: 2,
    category: "championship",
    resolution_date: null,
    outcome_count: answers.length,
    canonical_market_key: null,
    section: "props",
    top_outcomes: answers.map((answer, i) => ({ opening_probability: null, rank: i + 1, movement_24h: null, team_id: null, ...answer })),
  }) as unknown as LeagueMarket;

const draw = (drawn: React.ReactElement) => JSDOM.fragment(renderToStaticMarkup(drawn));

/** The words on screen, a space between any two pieces of text. */
function words(node: Node): string {
  const found: string[] = [];
  const read = (n: Node) => (n.nodeType === 3 ? found.push(n.textContent ?? "") : n.childNodes.forEach(read));
  read(node);
  return found.join(" ").replace(/\s+/g, " ");
}

/** What is printed right after each answer's name. */
const said = (node: Node, answers: Answer[]): Said =>
  Object.fromEntries(
    answers.map(({ name }) => [name, new RegExp(` ${name} ([<>]?\\d+%|Won|Lost|—|-)(?= |$)`).exec(words(node))?.[1] ?? "nothing"]),
  );

/** The market's own page, row by row. */
function onItsPage(answers: Answer[], name = NAME): Said {
  MARKET = {
    id: 2120,
    name,
    status: "open",
    source: "kalshi",
    category: "championship",
    llm_sport_category: "basketball",
    market_type: "field",
    mutually_exclusive: true,
    outcome_count: answers.length,
    bookmakers: [],
    outcomes: answers.map((answer, i) => ({
      rank: i + 1,
      opening_probability: null,
      probability_change_24h: null,
      american_odds: null,
      opening_american_odds: null,
      is_winner: false,
      resolution_source: null,
      last_updated: SEEN,
      ...answer,
    })),
  };
  const rows = [...draw(<FuturesDetailPage params={{ id: "2120" } as never} />).querySelectorAll('[data-testid="outcome-row"]')];
  return Object.fromEntries(
    answers.map(({ name: answer }) => {
      const row = rows.find((one) => one.textContent?.includes(answer));
      return [answer, /[<>]?\d+%/.exec(row?.textContent ?? "")?.[0] ?? "nothing"];
    }),
  );
}

const onALeaguePage = (one: LeagueMarket, sectionKey = "props") =>
  draw(<LeagueMarketSection sectionKey={sectionKey} label="Markets" markets={[one]} />);

function onAHub(one: LeagueMarket) {
  HUB = {
    competition: "harbor", label: "Harbor", title: "Harbor League", emoji: "⚓", blurb: "Made up.", tier: "T2",
    total_markets: 1, upcoming: [], sections: { futures: [one] },
  };
  return draw(<CompetitionHubPage />);
}

/** Every card that can draw this market says what its page says. */
function expectThePagesNumbers(answers: Answer[], name = NAME): Said {
  const page = onItsPage(answers, name);
  const one = market(answers, name);
  expect({ league: said(onALeaguePage(one), answers) }).toEqual({ league: page });
  expect({ hub: said(onAHub(one), answers) }).toEqual({ hub: page });
  if (answers.length === 2) expect({ series: said(onALeaguePage(one, "series"), answers) }).toEqual({ series: page });
  return page;
}

beforeAll(() => {
  jest.useFakeTimers({ now: NOW });
});
afterAll(() => {
  jest.useRealTimers();
});

const TOWNS: Answer[] = [
  { id: 71, name: "Ashfern", probability: 0.505, rendered_percent: 51 },
  { id: 72, name: "Pinecrest", probability: 0.255, rendered_percent: 25 },
  { id: 73, name: "Lakeside", probability: 0.145, rendered_percent: 14 },
  { id: 74, name: "Hillside", probability: 0.095, rendered_percent: 10 },
];
const teams = (first: number, sentFirst?: number | null, sentSecond?: number | null): Answer[] => [
  { id: 81, name: "Ashfern", probability: first, ...(sentFirst === undefined ? {} : { rendered_percent: sentFirst }) },
  { id: 82, name: "Pinecrest", probability: Math.round((1 - first) * 1000) / 1000, ...(sentSecond === undefined ? {} : { rendered_percent: sentSecond }) },
];

describe("a market with one winner", () => {
  test("shares one hundred on every card as it does on its page", () => {
    expect(expectThePagesNumbers(TOWNS)).toEqual({ Ashfern: "51%", Pinecrest: "25%", Lakeside: "14%", Hillside: "10%" });
  });

  test("does so when its answers are ranges, which a league page draws as a list with bars", () => {
    const names = ["0 to 9 wins", "10 to 19 wins", "20 to 29 wins", "30 wins or more"];
    const ranges = TOWNS.map((answer, i) => ({ ...answer, name: names[i], rendered_percent: [51, 26, 14, 9][i] }));
    expect(Object.values(expectThePagesNumbers(ranges, "Harbor League wins"))).toEqual(["51%", "26%", "14%", "9%"]);
  });

  test("prints what its page prints when a percent came for some answers only", () => {
    const some = TOWNS.map((answer, i) => (i % 2 ? { ...answer, rendered_percent: null } : answer));
    expect(expectThePagesNumbers(some)).toEqual({ Ashfern: "51%", Pinecrest: "26%", Lakeside: "14%", Hillside: "10%" });
  });

  test("never calls an open answer certain or impossible, whatever was sent", () => {
    const edge: Answer[] = [
      { id: 71, name: "Ashfern", probability: 0.996, rendered_percent: 100 },
      { id: 72, name: "Pinecrest", probability: 0.004, rendered_percent: 0 },
      { id: 73, name: "Lakeside", probability: 0.003, rendered_percent: 0 },
    ];
    expect(expectThePagesNumbers(edge)).toEqual({ Ashfern: ">99%", Pinecrest: "<1%", Lakeside: "<1%" });
  });

  test("keeps a result and a missing price, whatever was sent", () => {
    const over: Answer[] = [
      { ...TOWNS[0], settled: true, is_winner: true },
      { ...TOWNS[1], settled: true, is_winner: false },
      { ...TOWNS[2], probability: null },
    ];
    expect(said(onALeaguePage(market(over)), over)).toEqual({ Ashfern: "Won", Pinecrest: "Lost", Lakeside: "—" });
    expect(said(onAHub(market(over)), over)).toEqual({ Ashfern: "Won", Pinecrest: "Lost", Lakeside: "-" });
  });
});

describe("two teams", () => {
  test("at 51.5% and 48.5%, sent as 52% and 48%", () => {
    expect(expectThePagesNumbers(teams(0.515, 52, 48))).toEqual({ Ashfern: "52%", Pinecrest: "48%" });
  });

  test("at every half per cent, whichever way the spare point was sent, and when none was", () => {
    let compared = 0;
    for (let half = 101; half < 200; half += 2) {
      const first = half / 200;
      const down = Math.floor(first * 100);
      for (const sent of [down, down + 1, undefined, null]) {
        expectThePagesNumbers(teams(first, sent, typeof sent === "number" ? 100 - sent : sent));
        compared += 1;
      }
    }
    expect(compared).toBe(200);
  });
});

test("a market with several winners is sent no percents, and rounds each price as its page does", () => {
  const many = TOWNS.map(({ rendered_percent: _none, ...answer }, i) => ({ ...answer, probability: [0.795, 0.505, 0.255, 0.145][i] }));
  expect(expectThePagesNumbers(many)).toEqual({ Ashfern: "80%", Pinecrest: "51%", Lakeside: "26%", Hillside: "15%" });
});

describe("a live price on a league page", () => {
  const at = "2097-03-01T10:00:30.000000+00:00";
  const committed = (one: LeagueMarket, prices: number[]) => {
    const fresh = {
      items: [{
        type: "futures",
        data: {
          id: one.id, name: one.name, source: one.source, status: "open", outcome_count: prices.length,
          top_outcomes: one.top_outcomes.map((o, i) => ({ id: o.id, name: o.name, probability: prices[i], rank: null, movement: null, price_revision_at: at })),
        },
      }],
      built_at: 1,
      dispositions: { [`futures-${one.id}`]: "updated" },
    } as unknown as DiscoverPriceCards;
    return patchLeagueMarketFromBook(one, adoptLeagueMarketCards(new Map(), [one], fresh, new Set([one.id])));
  };
  const previewed = (one: LeagueMarket, prices: number[]) =>
    overlayLeagueMarketPreview(
      one,
      {
        [one.id]: {
          source: one.source,
          legs: Object.fromEntries(one.top_outcomes.map((o, i) => [String(o.id), { p: prices[i], observedAt: at, expiresAt: NOW + 60_000 }])),
        },
      } as never,
      NOW,
    );

  describe.each([["committed", committed], ["previewed", previewed]])("%s", (_how, move) => {
    test("replaces the percents sent with the old prices on every row of the card", () => {
      const live = move(market(TOWNS), [0.62, 0.2, 0.145, 0.035]);
      expect(said(onALeaguePage(live), TOWNS)).toEqual({ Ashfern: "62%", Pinecrest: "20%", Lakeside: "15%", Hillside: "4%" });
    });

    test("replaces them for two teams", () => {
      const answers = teams(0.515, 52, 48);
      expect(said(onALeaguePage(move(market(answers), [0.62, 0.38]), "series"), answers)).toEqual({ Ashfern: "62%", Pinecrest: "38%" });
    });

    test("replaces them on the page's yes-or-no board", () => {
      const answers: Answer[] = [
        { id: 91, name: "Yes", probability: 0.515, rendered_percent: 51 },
        { id: 92, name: "No", probability: 0.485, rendered_percent: 49 },
      ];
      const one = market(answers, "Will Ashfern win the Harbor League?");
      const board = (each: LeagueMarket) =>
        said(draw(<LeagueBinaryBoard binaries={partitionLeagueMarkets([each]).binaries} />), answers);
      expect(board(one)).toEqual({ Yes: "51%", No: "49%" });
      expect(board(move(one, [0.62, 0.38]))).toEqual({ Yes: "62%", No: "38%" });
    });
  });

  test("that changes nothing leaves the market as it came", () => {
    const one = market(TOWNS);
    expect(committed(one, TOWNS.map((answer) => answer.probability as number))).toBe(one);
  });
});
