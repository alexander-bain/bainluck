/**
 * #14071: a line that prints both answers of a market gives each the number it has above that
 * line and on the market's own page.
 *
 * The server sends most two-answer markets with their whole percents, and those were right.
 * Without them the line rounded whichever answer it names first, while the headline and the
 * page round the likelier one and give the other the rest. So with No ahead at 65.5% one card
 * said 34% and then "Yes 35%". These draw the real cards, rows and page. Every market is made up.
 */
import { JSDOM } from "jsdom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let MARKET: unknown = null;

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {}, prefetch: () => {} }),
  usePathname: () => "/discover",
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => ({
    data: (Array.isArray(key) ? key[0] : key) === "futures-market" ? MARKET : undefined,
    error: null,
    isLoading: false,
    mutate: () => {},
  }),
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
import { FuturesCard, FuturesCompactRow } from "@/components/discover/FuturesCard";
import LeagueBinaryBoard from "@/components/LeagueBinaryBoard";
import LeagueMarketSection from "@/components/LeagueMarketSection";
import SearchFamilyCard from "@/components/SearchFamilyCard";
import { SideMarketCard } from "@/components/politics/SideMarketCard";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedLeaderPercent } from "@/lib/renderedPercent";
import { twoOutcomePair } from "@/lib/twoOutcomeDisplay";
import type { FeedFuturesData, FeedItem } from "@/lib/types";

type Answer = { id: number; name: string; probability: number; rendered_percent?: number | null };

const NAME = "Will the Ashfern bridge open in 2097?";
/** The card has two layouts, picked by the market's id. This one leads with a picture. */
const PICTURE = { id: 2107, image_url: "https://images.pexels.com/photos/12345/pexels-photo-12345.jpeg" };
const nothing = { liked: false, setLiked: () => {}, trending: false };

const draw = (drawn: React.ReactElement) => JSDOM.fragment(renderToStaticMarkup(drawn));

/** The words on screen, a space between any two pieces of text. */
function words(node: Node | null): string {
  const found: string[] = [];
  const read = (n: Node) => (n.nodeType === 3 ? found.push(n.textContent ?? "") : n.childNodes.forEach(read));
  if (node) read(node);
  return found.join(" ").replace(/\s+/g, " ").trim();
}

/** The number printed right after each answer's name, and that no other number is printed for it. */
function said(node: Node | null, names = ["Yes", "No"]): Record<string, string> {
  const text = words(node);
  return Object.fromEntries(
    names.map((name) => {
      const numbers = [...text.matchAll(new RegExp(`(?<![A-Za-z])${name} ([<>]?\\d+%)`, "g"))].map((m) => m[1]);
      return [name, [...new Set(numbers)].join(" and ") || "nothing"];
    }),
  );
}

function market(answers: Answer[], extra: Record<string, unknown> = {}) {
  return {
    id: 2104,
    name: NAME,
    category: "entertainment",
    llm_sport_category: "entertainment",
    status: "open",
    source: "kalshi",
    market_type: "claim",
    market_tier: 3,
    section: "props",
    outcome_count: 2,
    resolution_date: null,
    total_volume: 120000,
    winner: null,
    image_url: null,
    bookmakers: [],
    top_outcomes: answers.map((answer, i) => ({ rank: i + 1, movement: null, movement_24h: null, ...answer })),
    ...extra,
  };
}

const feedItem = (answers: Answer[], extra = {}) =>
  ({ type: "futures", score: 80, reason: "", data: market(answers, extra) }) as unknown as FeedItem;

const card = (answers: Answer[], extra = {}) => {
  const item = feedItem(answers, extra);
  return draw(<FuturesCard item={item} data={item.data as FeedFuturesData} {...nothing} />);
};
const headline = (drawn: DocumentFragment) =>
  words(drawn.querySelector('[data-testid="futures-hero-probability"]'));

/** Every place that prints both answers of one market, each drawn from the same made-up prices. */
const PLACES: Record<string, (answers: Answer[]) => Node | null> = {
  "a Discover card": (answers) => card(answers).querySelector('[data-testid="futures-two-outcome-pair"]'),
  "a Discover card with a picture": (answers) =>
    card(answers, PICTURE).querySelector('[data-testid="futures-hero-second-outcome"]'),
  "a row on a grouped card": (answers) => {
    const item = feedItem(answers);
    return draw(<FuturesCompactRow item={item} data={item.data as FeedFuturesData} />).querySelector(
      '[data-testid="compact-row-two-outcome"]',
    );
  },
  "a search answer": (answers) => {
    const family = { family_key: "f", label: "Ashfern", more_count: 0, member_count: 1, members: [], headline: market(answers) };
    return draw(<SearchFamilyCard family={family as never} />).querySelector(
      '[data-testid="search-answer-two-outcome"]',
    );
  },
  "a league's yes-or-no board": (answers) => {
    const yes = answers.find((answer) => answer.name === "Yes")!;
    const row = { market: market(answers), answer: { probability: yes.probability, movement: null } };
    return draw(<LeagueBinaryBoard binaries={[row] as never} />);
  },
  "a section of a league's page": (answers) =>
    draw(<LeagueMarketSection sectionKey="props" label="Props" markets={[market(answers)] as never} />),
  "a politics side card": (answers) => {
    const rows = answers.map(({ probability, ...answer }) => ({ ...answer, prob: probability * 100 }));
    const side = { market_id: 2104, q: NAME, prob: rows[0].prob, src: "kalshi", outcome_count: 2, top_outcomes: rows };
    return draw(<SideMarketCard market={side as never} />);
  },
};

/** The two rows of the market's own page. */
function onItsPage(answers: Answer[]): Record<string, string> {
  MARKET = {
    ...market(answers),
    outcomes: answers.map((answer, i) => ({
      rank: i + 1,
      opening_probability: null,
      probability_change_24h: null,
      american_odds: null,
      opening_american_odds: null,
      is_winner: false,
      resolution_source: null,
      last_updated: "2097-03-01T10:00:00+00:00",
      ...answer,
    })),
  };
  const drawn = draw(<FuturesDetailPage params={{ id: "2104" } as never} />);
  return Object.fromEntries(
    [...drawn.querySelectorAll('[data-testid="outcome-row"]')].map((row) => {
      const text = words(row);
      const name = /(?<![A-Za-z])(Yes|No)(?![A-Za-z])/.exec(text)?.[1] ?? text;
      return [name, /[<>]?\d+%/.exec(text)?.[0] ?? "nothing"];
    }),
  );
}

beforeAll(() => {
  jest.useFakeTimers({ now: new Date("2097-03-01T10:01:00Z") });
});
afterAll(() => {
  jest.useRealTimers();
});

describe.each([
  ["No is ahead on a half per cent", 0.345, 0.655, { Yes: "34%", No: "66%" }],
  ["Yes is ahead on a half per cent", 0.655, 0.345, { Yes: "66%", No: "34%" }],
  ["the two are level on a half per cent", 0.495, 0.505, { Yes: "49%", No: "51%" }],
  ["the prices are whole", 0.34, 0.66, { Yes: "34%", No: "66%" }],
  ["one side is nearly certain", 0.004, 0.996, { Yes: "<1%", No: ">99%" }],
])("when %s and no percents were sent", (_when, yes, no, expected) => {
  const rows: Answer[] = [
    { id: 41, name: "Yes", probability: yes },
    { id: 42, name: "No", probability: no },
  ];
  const orders: Array<[string, Answer[]]> = [["Yes first", rows], ["No first", [...rows].reverse()]];

  test.each(orders)("its own page says so, %s", (_order, answers) => {
    expect(onItsPage(answers)).toEqual(expected);
  });

  describe.each(orders)("%s", (_order, answers) => {
    test.each(Object.entries(PLACES))("%s says the same", (_place, drawnAt) => {
      expect(said(drawnAt(answers))).toEqual(expected);
    });
  });
});

describe("the line under a card's headline", () => {
  test("never gives an answer a second number", () => {
    for (const extra of [{}, PICTURE]) {
      const drawn = card(
        [
          { id: 42, name: "No", probability: 0.655 },
          { id: 41, name: "Yes", probability: 0.345 },
        ],
        extra,
      );
      expect(headline(drawn)).toBe("34%");
      expect(said(drawn)).toEqual({ Yes: "34%", No: "66%" });
    }
  });

  test("starts with the headline's number whatever was sent, and shares one hundred", () => {
    const sent: Array<[string, (whole: number) => Partial<Answer>, (whole: number) => Partial<Answer>]> = [
      ["no percents", () => ({}), () => ({})],
      ["empty percents", () => ({ rendered_percent: null }), () => ({ rendered_percent: null })],
      ["one percent, the first answer's", (whole) => ({ rendered_percent: whole }), () => ({})],
      ["one percent, the other answer's", () => ({}), (whole) => ({ rendered_percent: 100 - whole })],
      ["both", (whole) => ({ rendered_percent: whole }), (whole) => ({ rendered_percent: 100 - whole })],
    ];
    let compared = 0;
    for (const [what, first, second] of sent) {
      for (let step = 1; step < 200; step += 1) {
        for (const total of [995, 1000, 1005]) {
          const a = (step * 5) / 1000;
          const b = (total - step * 5) / 1000;
          if (b <= 0 || b >= 1) continue;
          const whole = Math.floor((step * 5) / 10);
          const answers = [
            { name: "Avery Stone", probability: a, ...first(whole) },
            { name: "Blake Rivers", probability: b, ...second(whole) },
          ];
          for (const order of [answers, [...answers].reverse()]) {
            const above = formatProbabilityPercent(a, { rendered: renderedLeaderPercent(order, answers[0]) });
            const pair = twoOutcomePair(order, answers[0])!;
            expect([what, a, b, pair[0].percentText]).toEqual([what, a, b, above]);
            expect([what, a, b, pair[0].renderedPercent! + pair[1].renderedPercent!]).toEqual([what, a, b, 100]);
            compared += 1;
          }
        }
      }
    }
    expect(compared).toBeGreaterThan(5000);
  });

  test("leaves percents that were sent as they came, one hundred or not", () => {
    for (const [a, wholeA, b, wholeB] of [[0.664, 67, 0.336, 33], [0.635, 63, 0.36, 36]]) {
      const pair = twoOutcomePair([
        { name: "Avery Stone", probability: a, rendered_percent: wholeA },
        { name: "Blake Rivers", probability: b, rendered_percent: wholeB },
      ])!;
      expect(pair.map((side) => side.percentText)).toEqual([`${wholeA}%`, `${wholeB}%`]);
    }
  });
});
