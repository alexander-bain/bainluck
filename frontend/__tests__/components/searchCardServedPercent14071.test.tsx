/**
 * #14071: a market's own card in Search prints the percents its page prints.
 *
 * The server sends a whole percent with each answer, and the page prints it. The card rounded
 * the price again. With Yes at 51.5%, sent as 51%, the card said 52% while the page, and the
 * same market in a group, said 51%. The line and the strip above the card copy the card, so
 * they were off with it. These draw the real cards and the real page. Every market is made up.
 */
import { JSDOM } from "jsdom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let MARKET: unknown = null;

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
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
import FuturesCard from "@/components/FuturesCard";
import SearchFamilyCard from "@/components/SearchFamilyCard";
import SearchInstantAnswerStrip from "@/components/SearchInstantAnswerStrip";
import SearchMatchedOutcomeLine from "@/components/SearchMatchedOutcomeLine";
import type { DiscoverPriceCards } from "@/lib/discover/priceRefresh";
import { adoptSearchPriceCards, liveSearchMarket } from "@/lib/searchFuturesStream";
import type { FuturesFamily, FuturesMarket, SearchInstantAnswer } from "@/lib/types";

type Answer = {
  id: number;
  name: string;
  probability: number;
  rendered_percent?: number | null;
  is_winner?: boolean;
  resolution_source?: string | null;
};
type Said = Record<string, string>;

const SEEN = "2097-03-01T10:00:00+00:00";
const NOW = Date.parse("2097-03-01T10:01:00Z");

/** A made-up market as Search sends it: `top_outcomes`, each with what came for it. */
const market = (answers: Answer[], extra: Record<string, unknown> = {}) =>
  ({
    id: 2114,
    name: "What will Ashfern build first in 2097?",
    status: "open",
    source: "kalshi",
    category: "entertainment",
    llm_sport_category: "entertainment",
    market_type: "field",
    mutually_exclusive: true,
    outcome_count: answers.length,
    resolution_date: null,
    bookmakers: [],
    top_outcomes: answers.map((answer) => ({ movement: null, american_odds: null, is_winner: null, ...answer })),
    ...extra,
  }) as unknown as FuturesMarket;

const draw = (drawn: React.ReactElement) => JSDOM.fragment(renderToStaticMarkup(drawn));

/** Every row of the market's own page, its percent by its answer's name. */
function onItsPage(answers: Answer[], extra: Record<string, unknown> = {}): Said {
  MARKET = {
    ...market(answers, extra),
    top_outcomes: undefined,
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
  const rows = [...draw(<FuturesDetailPage params={{ id: "2114" } as never} />).querySelectorAll('[data-testid="outcome-row"]')];
  return Object.fromEntries(
    answers.map(({ name }) => {
      const row = rows.find((one) => one.textContent?.includes(name));
      return [name, /[<>]?\d+%/.exec(row?.textContent ?? "")?.[0] ?? "nothing"];
    }),
  );
}

/** Every row of a card. Where a percent was sent, the bar beside it is read aloud as the same number. */
function rowsOf(drawn: DocumentFragment, one: FuturesMarket): Said {
  const sent = new Map((one.top_outcomes ?? one.outcomes ?? []).map((answer) => [answer.name, answer.rendered_percent]));
  return Object.fromEntries(
    [...drawn.querySelectorAll("[data-outcome-label]")].map((label) => {
      const row = label.parentElement!.parentElement!.parentElement!;
      const [name, number] = [label.textContent ?? "", row.querySelector(".tabular-nums")?.textContent ?? "nothing"];
      if (sent.get(name) != null && /^\d/.test(number)) {
        expect([name, row.querySelector("[role=progressbar]")?.getAttribute("aria-valuenow")]).toEqual([name, number.replace("%", "")]);
      }
      return [name, number];
    }),
  );
}

const card = (one: FuturesMarket) => rowsOf(draw(<FuturesCard market={one} showSport readsOpenFieldOuts />), one);

/** The strip above the results, for one answer of this market. A second row fills it to its fewest. */
function strip(one: FuturesMarket, answer: Answer): string | undefined {
  const other = market([{ id: 91, name: "Lakeside", probability: 0.4 }], { id: 2199, name: "Another market" });
  const served = {
    label: answer.name,
    entity_id: null,
    rows: [one, other].map((each, i) => ({
      market_id: each.id,
      outcome_id: i === 0 ? answer.id : 91,
      label: each.name,
      probability: 0.4,
    })),
  } as unknown as SearchInstantAnswer;
  return draw(<SearchInstantAnswerStrip answer={served} markets={[one, other]} />)
    .querySelector(`[data-testid="search-instant-answer-row-${one.id}"] .tabular-nums`)?.textContent ?? undefined;
}

/** The line over the card, when the search names this answer. */
function line(one: FuturesMarket, answer: Answer): string | undefined {
  const named = { ...one, matched_outcome: { id: answer.id, name: answer.name, probability: answer.probability, rank: 2, entity_id: null } };
  return draw(<SearchMatchedOutcomeLine market={named as FuturesMarket} />).querySelector(".tabular-nums")?.textContent ?? undefined;
}

/** Card, line and strip say what the page says, for every answer. */
function expectThePagesNumbers(answers: Answer[], extra: Record<string, unknown> = {}): Said {
  const page = onItsPage(answers, extra);
  const one = market(answers, extra);
  expect(card(one)).toEqual(page);
  for (const answer of answers) {
    expect([answer.name, line(one, answer), strip(one, answer)]).toEqual([answer.name, page[answer.name], page[answer.name]]);
  }
  return page;
}

beforeAll(() => {
  jest.useFakeTimers({ now: NOW });
});
afterAll(() => {
  jest.useRealTimers();
});

const BRIDGE = { name: "Will the Ashfern bridge open in 2097?", market_type: "binary_child" };
const yesNo = (yes: number, sentYes?: number | null, sentNo?: number | null): Answer[] => [
  { id: 51, name: "Yes", probability: yes, ...(sentYes === undefined ? {} : { rendered_percent: sentYes }) },
  { id: 52, name: "No", probability: Math.round((1 - yes) * 1000) / 1000, ...(sentNo === undefined ? {} : { rendered_percent: sentNo }) },
];

describe("a yes-or-no market", () => {
  test.each([
    ["Yes listed first", (rows: Answer[]) => rows],
    ["No listed first", (rows: Answer[]) => [...rows].reverse()],
  ])("at 51.5%%, sent as 51%%: the card, its line, its strip, its page and a group agree, %s", (_order, order) => {
    const answers = order(yesNo(0.515, 51, 49));
    expect(expectThePagesNumbers(answers, BRIDGE)).toEqual({ Yes: "51%", No: "49%" });
    const family = { family_key: "f", label: "Ashfern", headline: market(answers, BRIDGE), members: [], more_count: 0, member_count: 1 };
    const row = draw(<SearchFamilyCard family={family as unknown as FuturesFamily} />).querySelector('[data-testid="search-answer-two-outcome"]');
    expect(row?.textContent).toMatch(/Yes 51%/);
    expect(row?.textContent).toMatch(/No 49%/);
  });

  test("at every half per cent, whichever way the spare point was sent, and when none was", () => {
    let compared = 0;
    for (let half = 1; half < 200; half += 2) {
      const yes = half / 200;
      const down = Math.floor(yes * 100);
      for (const sent of [down, down + 1, undefined, null]) {
        const answers = yesNo(yes, sent, typeof sent === "number" ? 100 - sent : sent);
        expect([yes, sent, card(market(answers, BRIDGE))]).toEqual([yes, sent, onItsPage(answers, BRIDGE)]);
        compared += 1;
      }
    }
    expect(compared).toBe(400);
  });
});

describe("a market of several answers", () => {
  const TOWNS: Answer[] = [
    { id: 61, name: "Ashfern", probability: 0.505, rendered_percent: 50 },
    { id: 62, name: "Pinecrest", probability: 0.255, rendered_percent: 25 },
    { id: 63, name: "Lakeside", probability: 0.145, rendered_percent: 15 },
    { id: 64, name: "Hillside", probability: 0.095, rendered_percent: 10 },
  ];

  test("prints the percents that share one hundred, as its page does", () => {
    expect(expectThePagesNumbers(TOWNS)).toEqual({ Ashfern: "50%", Pinecrest: "25%", Lakeside: "15%", Hillside: "10%" });
  });

  test("prints what its page prints when a percent came for some answers only", () => {
    const some = TOWNS.map((answer, i) => (i % 2 ? { ...answer, rendered_percent: null } : answer));
    expect(expectThePagesNumbers(some)).toEqual({ Ashfern: "50%", Pinecrest: "26%", Lakeside: "15%", Hillside: "10%" });
  });

  test("never calls an open answer certain or impossible, whatever was sent", () => {
    const edge: Answer[] = [
      { id: 61, name: "Ashfern", probability: 0.996, rendered_percent: 100 },
      { id: 62, name: "Pinecrest", probability: 0.004, rendered_percent: 0 },
      { id: 63, name: "Lakeside", probability: 0.003, rendered_percent: 0 },
    ];
    expect(expectThePagesNumbers(edge)).toEqual({ Ashfern: ">99%", Pinecrest: "<1%", Lakeside: "<1%" });
  });

  test("a finished one keeps its results, not the last percent sent", () => {
    const over = TOWNS.map((answer, i) => ({ ...answer, is_winner: i === 0, resolution_source: "api_settlement" }));
    expect(card(market(over, { status: "resolved" }))).toEqual({ Ashfern: "Won", Pinecrest: "Lost", Lakeside: "Lost", Hillside: "Lost" });
  });
});

test("a pinned market's card on My Stuff, which holds the page's own answer, prints the page's percents", () => {
  const answers = yesNo(0.515, 51, 49);
  const page = onItsPage(answers, BRIDGE);
  expect(card(MARKET as FuturesMarket)).toEqual(page);
  expect(page).toEqual({ Yes: "51%", No: "49%" });
});

test("after a live price in Search, the card and its strip print the new price, not the percent sent with the old one", () => {
  const [yes, no] = yesNo(0.515, 51, 49);
  const served = market([yes, no], BRIDGE);
  const at = "2097-03-01T10:00:30.000000+00:00";
  const fresh = {
    items: [{
      type: "futures",
      data: {
        id: served.id, name: served.name, source: served.source, status: "open", outcome_count: 2,
        outcome_revision_at: { 51: at, 52: at },
        top_outcomes: [[51, 0.62], [52, 0.38]].map(([id, probability]) => ({
          id, name: String(id), probability, rank: null, movement: null, price_revision_at: at,
        })),
      },
    }],
    built_at: 1,
    dispositions: { [`futures-${served.id}`]: "updated" },
  } as unknown as DiscoverPriceCards;
  const book = adoptSearchPriceCards(new Map(), [served], fresh, new Set([served.id]));
  const live = liveSearchMarket(served, book, {}, NOW);
  expect(card(live)).toEqual({ Yes: "62%", No: "38%" });
  expect([strip(live, yes), strip(live, no)]).toEqual(["62%", "38%"]);
});
