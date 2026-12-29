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
  type LeagueMarketBook,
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
/** The towns at these prices, each with the percent the server sent. */
const field = (prices: number[], sent: number[]): Answer[] =>
  prices.map((probability, i) => ({ ...[...TOWNS, { id: 75, name: "Riverton" }][i], probability, rendered_percent: sent[i] }));
/** The same from prices in cents that add up to 101, before the server shares one hundred out over them. */
const four = (cents: number[], sent: number[]) => field(cents.map((cent) => Math.round((cent / 101) * 1e8) / 1e8), sent);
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
  /** The market after the server's live price answers, one after another. Each prices some answers, as it was sent them. */
  const after = (one: LeagueMarket, ...sent: Pick<Answer, "id" | "name" | "probability" | "rendered_percent">[][]) => {
    let book: LeagueMarketBook = new Map();
    for (const rows of sent) {
      const fresh = {
        items: [{
          type: "futures",
          data: {
            id: one.id, name: one.name, source: one.source, status: "open", outcome_count: one.outcome_count,
            ...(rows.every((row) => row.rendered_percent != null) ? { full_field_rendered: true } : {}),
            top_outcomes: rows.map((row) => ({ rank: null, movement: null, price_revision_at: at, ...row })),
          },
        }],
        built_at: 1,
        dispositions: { [`futures-${one.id}`]: "updated" },
      } as unknown as DiscoverPriceCards;
      book = adoptLeagueMarketCards(book, [one], fresh, new Set([one.id]));
    }
    return patchLeagueMarketFromBook(one, book);
  };
  const committed = (one: LeagueMarket, prices: number[]) =>
    after(one, one.top_outcomes.map(({ id, name }, i) => ({ id, name, probability: prices[i] })));
  const previewed = (one: LeagueMarket, prices: number[], expiresAt = NOW + 60_000) =>
    overlayLeagueMarketPreview(
      one,
      {
        [one.id]: {
          source: one.source,
          legs: Object.fromEntries(prices.map((p, i) => [String(one.top_outcomes[i].id), { p, observedAt: at, expiresAt }])),
        },
      } as never,
      NOW,
    );

  describe.each([["committed", committed], ["previewed", (one: LeagueMarket, prices: number[]) => previewed(one, prices)]])("%s", (_how, move) => {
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

  test("brings its own percents, and every card prints them, as the page does", () => {
    const yesNo = "Will Ashfern win the Harbor League?";
    let compared = 0;
    for (let half = 101; half < 200; half += 2) {
      for (const spare of [0, 1]) {
        const down = Math.floor(half / 2) + spare;
        const moved = teams(half / 200, down, 100 - down);
        const live = after(market(teams(0.515, 52, 48)), moved);
        const page = onItsPage(moved);
        const cards = [said(onALeaguePage(live, "series"), moved), said(onALeaguePage(live), moved)];
        expect([half, spare, ...cards]).toEqual([half, spare, page, page]);
        const sides = moved.map((answer, i) => ({ ...answer, name: ["Yes", "No"][i] }));
        const asked = after(market(teams(0.515, 51, 49).map((answer, i) => ({ ...answer, name: sides[i].name })), yesNo), sides);
        const board = draw(<LeagueBinaryBoard binaries={partitionLeagueMarkets([asked]).binaries} />);
        expect([half, spare, said(board, sides)]).toEqual([half, spare, onItsPage(sides, yesNo)]);
        compared += 1;
      }
    }
    expect(compared).toBe(100);
  });

  test("brings them for a field too, shared out of the new prices", () => {
    const now = field([0.505, 0.255, 0.24], [51, 25, 24]);
    const live = said(onALeaguePage(after(market(field([0.5, 0.26, 0.24], [50, 26, 24])), now)), now);
    expect(live).toEqual(onItsPage(now));
    expect(live).toEqual({ Ashfern: "51%", Pinecrest: "25%", Lakeside: "24%" });
  });

  test("changes a percent whose price stayed, when another answer's price moved the shares", () => {
    const before = field([0.305, 0.25, 0.2, 0.125, 0.12], [30, 25, 20, 13, 12]);
    const now = field([0.305, 0.25, 0.2, 0.13, 0.115], [31, 25, 20, 13, 11]);
    // A live answer prices the three likeliest. The other two keep what they had.
    const expected = { ...onItsPage(now), Riverton: "12%" };
    expect(expected).toEqual({ Ashfern: "31%", Pinecrest: "25%", Lakeside: "20%", Hillside: "13%", Riverton: "12%" });
    expect(said(onALeaguePage(after(market(before), now.slice(0, 3))), now)).toEqual(expected);
    // The same when an earlier answer had sent the old shares at the same moment.
    expect(said(onALeaguePage(after(market(before), before.slice(0, 3), now.slice(0, 3))), now)).toEqual(expected);
  });

  test("shares one hundred on the whole card: the one answer it leaves out has the rest", () => {
    const before = four([39.5, 27.5, 25.5, 8.5], [39, 27, 25, 9]);
    const now = four([40, 27, 25.5, 8.5], [40, 27, 25, 8]);
    const page = onItsPage(now);
    expect(page).toEqual({ Ashfern: "40%", Pinecrest: "27%", Lakeside: "25%", Hillside: "8%" });
    const first = after(market(before), now.slice(0, 3));
    // The first answer after the page opens, one after another, and after a previewed price has run out.
    for (const live of [first, after(market(before), before.slice(0, 3), now.slice(0, 3)), previewed(first, [0.42], NOW - 1)]) {
      expect(said(onALeaguePage(live), now)).toEqual(page);
    }
    // While a price is only previewed there is nothing to share out, and every row is rounded.
    expect(said(onALeaguePage(previewed(first, [0.42])), now)).toEqual({ ...page, Ashfern: "42%" });
    // Hillside at 8.5% has 8% of these, where its price alone would round to 9%.
    const spare = field([0.406, 0.276, 0.233, 0.085], [41, 28, 23, 8]);
    const live = onALeaguePage(after(market(field([0.4, 0.28, 0.235, 0.085], [40, 28, 24, 8])), spare.slice(0, 3)));
    expect(said(live, spare)).toEqual({ Ashfern: "41%", Pinecrest: "28%", Lakeside: "23%", Hillside: "8%" });
    expect(said(live, spare)).toEqual(onItsPage(spare));
  });

  test("gives no rest unless the prices on the card add up to one", () => {
    const before = four([39.5, 27.5, 25.5, 8.5], [39, 27, 25, 9]);
    const now = four([44, 30, 22, 5], [44, 30, 22, 4]);
    // Hillside's own price fell too, but no answer has said so: its row goes on as it would without percents.
    expect(said(onALeaguePage(after(market(before), now.slice(0, 3))), now).Hillside).toBe("8%");
    const half = four([39.5, 27.5, 24.5, 9.5], [39, 27, 24, 10]);
    expect(said(onALeaguePage(after(market(half), now.slice(0, 3))), now).Hillside).toBe("9%");
    // Two are left out here, on the card or off it. The 9% that is left is not Hillside's alone.
    const five = field([0.39, 0.28, 0.24, 0.084, 0.006], [39, 28, 24, 8, 1]);
    for (const shown of [five, five.slice(0, 4)]) {
      const live = after({ ...market(shown), outcome_count: 5 }, field([0.4, 0.27, 0.24], [40, 27, 24]));
      expect(said(onALeaguePage(live), shown).Hillside).toBe("8%");
    }
    // Nobody bids on Hillside here, so the server gives it no share: the other three have 98 between them.
    const open = field([0.54162487, 0.34603811, 0.1003009, 0.01203611], [54, 35, 10, 1]);
    const live = onALeaguePage(after(market(open), field([0.53, 0.355, 0.1], [53, 35, 10])));
    const { rendered_percent: _none, ...unbid } = { ...open[3], probability: 0.012 };
    expect(said(live, open)).toEqual({ Ashfern: "53%", Pinecrest: "35%", Lakeside: "10%", Hillside: "1%" });
    expect(said(live, open)).toEqual(onItsPage([...field([0.53, 0.355, 0.1], [53, 35, 10]), unbid]));
  });

  test("leaves no percent of an earlier answer beside those of the newest", () => {
    const before = field([0.3, 0.25, 0.165, 0.155, 0.13], [30, 25, 16, 16, 13]);
    const second = field([0.3, 0.25, 0.165, 0.175, 0.11], [30, 25, 16, 18, 11]);
    // The second answer prices Hillside in place of Lakeside, whose price has not changed since the first.
    const live = after(market(before), before.slice(0, 3), [second[0], second[1], second[3]]);
    expect(said(onALeaguePage(live), before)).toEqual({ Ashfern: "30%", Pinecrest: "25%", Hillside: "18%", Lakeside: "17%", Riverton: "13%" });
  });

  test("that changes nothing leaves the market as it came, and so does one that brings percents to a market sent none", () => {
    const one = market(TOWNS);
    expect(committed(one, TOWNS.map((answer) => answer.probability as number))).toBe(one);
    expect(after(one, TOWNS.slice(0, 3))).toBe(one);
    const none = market(teams(0.515));
    expect(after(none, teams(0.515, 52, 48))).toBe(none);
    const lone = (probability: number): Answer[] => [{ id: 81, name: "Ashfern", probability }];
    expect(said(onALeaguePage(after(market(lone(0.97)), lone(0.991))), lone(0.991))).toEqual(onItsPage(lone(0.991)));
  });
});
