/**
 * #14071: a grouped row in Search prints the whole percent the server sent for its leader.
 *
 * A market has one whole percent for each answer, and its own page prints it. A group's row
 * rounded the leader's price instead: a leader at 50.5%, sent as 50%, said 51% in the group.
 * The strip above the results repeats the row's number, so the two move together. These draw
 * the real group, the real strip and the real page. Every market is made up.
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
import SearchFamilyCard from "@/components/SearchFamilyCard";
import SearchInstantAnswerStrip from "@/components/SearchInstantAnswerStrip";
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

const SEEN = "2097-03-01T10:00:00+00:00";
const NOW = Date.parse("2097-03-01T10:01:00Z");

/** A made-up market as Search sends it. */
const market = (answers: Answer[], extra: Record<string, unknown> = {}) =>
  ({
    id: 2114,
    name: "Which town hosts the river games?",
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

/** The towns at these prices, each with the percent sent for it, if one was. */
const towns = (prices: number[], sent: (number | null)[] = []): Answer[] =>
  prices.map((probability, i) => ({
    id: 61 + i,
    name: ["Pinecrest", "Ashfern", "Hillside", "Lakeside"][i],
    probability,
    ...(sent[i] == null ? {} : { rendered_percent: sent[i] }),
  }));

const draw = (drawn: React.ReactElement) => JSDOM.fragment(renderToStaticMarkup(drawn));

/** The words of a drawing, in order. */
function words(drawn: DocumentFragment): string {
  const found: string[] = [];
  const read = (node: Node) => (node.nodeType === 3 ? found.push(node.textContent!.trim()) : node.childNodes.forEach(read));
  read(drawn);
  return found.filter(Boolean).join(" ");
}

const percentAfter = (name: string, text: string) => new RegExp(` ${name} (?:· )?([<>]?\\d+%)`).exec(text)?.[1];

/** What the market's row in a group prints beside this answer. */
function inAGroup(one: FuturesMarket, answer: Answer, asMember = false): string | undefined {
  const other = market([{ id: 91, name: "Riverton", probability: 0.4 }], { id: 2199, name: "Another market" });
  const family = { family_key: "f", label: "River games", headline: asMember ? other : one, members: [asMember ? one : other], more_count: 0, member_count: 2 };
  return percentAfter(answer.name, words(draw(<SearchFamilyCard family={family as unknown as FuturesFamily} />)));
}

/** What the strip above the results prints for this answer. A second row fills it to its fewest. */
function strip(one: FuturesMarket, answer: Answer, grouped = true): string | undefined {
  const other = market([{ id: 91, name: "Riverton", probability: 0.4 }], { id: 2199, name: "Another market" });
  const served = {
    label: answer.name,
    entity_id: null,
    rows: [one, other].map((each, i) => ({ market_id: each.id, outcome_id: i === 0 ? answer.id : 91, label: each.name, probability: 0.4 })),
  } as unknown as SearchInstantAnswer;
  return draw(<SearchInstantAnswerStrip answer={served} markets={grouped ? [other] : [one, other]} grouped={grouped ? [one] : []} />)
    .querySelector(`[data-testid="search-instant-answer-row-${one.id}"] .tabular-nums`)?.textContent ?? undefined;
}

/** What the market's own page prints for this answer. */
function onItsPage(answers: Answer[], answer: Answer): string | undefined {
  MARKET = {
    ...market(answers),
    top_outcomes: undefined,
    outcomes: answers.map((each, i) => ({
      rank: i + 1,
      opening_probability: null,
      probability_change_24h: null,
      american_odds: null,
      opening_american_odds: null,
      is_winner: false,
      resolution_source: null,
      last_updated: SEEN,
      ...each,
    })),
  };
  const rows = [...draw(<FuturesDetailPage params={{ id: "2114" } as never} />).querySelectorAll('[data-testid="outcome-row"]')];
  return /[<>]?\d+%/.exec(rows.find((row) => row.textContent?.includes(answer.name))?.textContent ?? "")?.[0];
}

beforeAll(() => {
  jest.useFakeTimers({ now: NOW });
});
afterAll(() => {
  jest.useRealTimers();
});

describe("#14071: a grouped row's leader", () => {
  test("at 50.5%, sent as 50%, says 50% in the group, in the strip and on the market's page", () => {
    const answers = towns([0.505, 0.255, 0.145, 0.095], [50, 26, 15, 9]);
    const one = market(answers);
    expect([inAGroup(one, answers[0]), inAGroup(one, answers[0], true), strip(one, answers[0]), onItsPage(answers, answers[0])])
      .toEqual(["50%", "50%", "50%", "50%"]);
  });

  test("says what the page says at every half per cent, whichever way the server shared it", () => {
    for (let half = 3; half < 198; half += 1) {
      const probability = half / 200;
      for (const sent of new Set([Math.floor(half / 2), Math.ceil(half / 2)])) {
        const answers = towns([probability, (1 - probability) * 0.6, (1 - probability) * 0.4], [sent, null, null]);
        const [one, page] = [market(answers), onItsPage(answers, answers[0])];
        expect([half, sent, inAGroup(one, answers[0]), strip(one, answers[0])]).toEqual([half, sent, page, page]);
      }
    }
  });

  test("never says 0% or 100% while the market is open, whatever was sent", () => {
    const sure = towns([0.996, 0.003, 0.001], [100, 0, 0]);
    const long = towns([0.004, 0.003, 0.002], [0, 0, 0]);
    expect([inAGroup(market(sure), sure[0]), strip(market(sure), sure[0])]).toEqual([">99%", ">99%"]);
    expect([inAGroup(market(long), long[0]), strip(market(long), long[0])]).toEqual(["<1%", "<1%"]);
  });

  test("is rounded from its price when no percent came", () => {
    const plain = towns([0.505, 0.255, 0.145, 0.095]);
    expect([inAGroup(market(plain), plain[0]), strip(market(plain), plain[0])]).toEqual(["51%", "51%"]);
  });

  test.each([["52%", "the percent it brought", [52, 25, 14, 9]], ["53%", "its price rounded, when it brought none", []]] as const)(
    "after a new price says %s: %s", (said, _why, sent) => {
      const one = market(towns([0.505, 0.255, 0.145, 0.095], [50, 26, 15, 9]));
      const now = towns([0.525, 0.245, 0.14, 0.09], [...sent]);
      const fresh = {
        items: [{ type: "futures", data: { id: one.id, name: one.name, source: "kalshi", status: "open", outcome_count: 4, top_outcomes: now.map((o, i) => ({ ...o, rank: i + 1, movement: null, price_revision_at: SEEN })) } }],
        built_at: 1,
        dispositions: { [`futures-${one.id}`]: "updated" },
      } as unknown as DiscoverPriceCards;
      const live = liveSearchMarket(one, adoptSearchPriceCards(new Map(), [one], fresh, new Set([one.id])), {}, NOW);
      expect([inAGroup(live, now[0]), strip(live, now[0]), onItsPage(now, now[0])]).toEqual([said, said, said]);
    });

  test("that has a result still says the result, not a percent", () => {
    const text = (extra: Partial<Answer>) => {
      const answers = towns([0.505, 0.255, 0.24], [50, 26, 24]);
      const one = market([{ ...answers[0], ...extra }, ...answers.slice(1)]);
      const family = { family_key: "f", label: "River games", headline: one, members: [], more_count: 0, member_count: 1 };
      return words(draw(<SearchFamilyCard family={family as unknown as FuturesFamily} />));
    };
    expect(text({ is_winner: true, resolution_source: "api_settlement" })).toMatch(/Pinecrest Won$/);
    expect(text({})).toMatch(/Pinecrest 50%$/);
  });
});

describe("#14071: the strip says what the group's row says", () => {
  // Every kind of row a group draws, each with the answer the strip names.
  const kinds: [string, (half: number) => { answers: Answer[]; named: number; extra?: Record<string, unknown> }][] = [
    ["its leader", (half) => ({ answers: towns([half / 200, 0.3, 0.2], [Math.floor(half / 2), 30, 20]), named: 0 })],
    ["another answer the search names", (half) => ({
      answers: towns([0.4, half / 200, 0.1], [41, Math.floor(half / 2), 10]),
      named: 1,
      extra: { matched_outcome: { id: 62, name: "Ashfern", probability: half / 200, rank: 2, entity_id: null } },
    })],
    ["a named answer the server put first", (half) => ({
      answers: towns([half / 200, 0.4, 0.1], [Math.floor(half / 2), 41, 10]),
      named: 0,
      extra: { matched_outcome: { id: 61, name: "Pinecrest", probability: half / 200, rank: 2, entity_id: null } },
    })],
    ["one side of two, both sent", (half) => ({ answers: towns([half / 200, 1 - half / 200], [Math.floor(half / 2), 100 - Math.floor(half / 2)]), named: 0 })],
    ["one side of two, only that one sent", (half) => ({ answers: towns([half / 200, 1 - half / 200], [Math.floor(half / 2), null]), named: 0 })],
    ["one side of two, none sent", (half) => ({ answers: towns([half / 200, 1 - half / 200]), named: 0 })],
    ["the rung a ladder leads with", (half) => ({
      answers: [0.97, half / 200, 0.03].map((probability, i) => ({ id: 71 + i, name: `Above ${3 + i} boats`, probability, rendered_percent: Math.floor(probability * 100 + 1e-9) })),
      named: 1,
      extra: { mutually_exclusive: false },
    })],
  ];

  test.each(kinds)("for %s", (_kind, make) => {
    for (let half = 7; half < 194; half += 1) {
      const { answers, named, extra } = make(half);
      const one = market(answers, extra);
      const row = inAGroup(one, answers[named]);
      expect(row).toMatch(/%$/);
      expect([half, strip(one, answers[named])]).toEqual([half, row]);
    }
  });

  test("and an answer the row does not draw keeps its own number, not the leader's", () => {
    const answers = towns([0.505, 0.255, 0.145, 0.095], [50, 26, 15, 9]);
    expect(inAGroup(market(answers), answers[1])).toBeUndefined();
    expect(strip(market(answers), answers[1])).toBe("26%");
  });
});
