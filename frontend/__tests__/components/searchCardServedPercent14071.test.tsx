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
import type { MarketPreviews } from "@/lib/discover/marketPreview";
import type { DiscoverPriceCards } from "@/lib/discover/priceRefresh";
import { adoptSearchPriceCards, liveSearchMarket, type SearchPriceBook } from "@/lib/searchFuturesStream";
import { matchedOutcomeDisplay } from "@/lib/searchMatchedOutcome";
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
function strip(one: FuturesMarket, answer: Answer, grouped = false): string | undefined {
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
  return draw(<SearchInstantAnswerStrip answer={served} markets={grouped ? [other] : [one, other]} grouped={grouped ? [one] : []} />)
    .querySelector(`[data-testid="search-instant-answer-row-${one.id}"] .tabular-nums`)?.textContent ?? undefined;
}

/** What the market's row in a group prints beside this answer. */
function inAGroup(one: FuturesMarket, answer: Answer): string | undefined {
  const family = { family_key: "f", label: "Ashfern", headline: one, members: [], more_count: 0, member_count: 1 };
  const found: string[] = [];
  const read = (node: Node) => (node.nodeType === 3 ? found.push(node.textContent!.trim()) : node.childNodes.forEach(read));
  read(draw(<SearchFamilyCard family={family as unknown as FuturesFamily} />));
  return new RegExp(` ${answer.name} (?:· )?([<>]?\\d+%)`).exec(found.filter(Boolean).join(" "))?.[1];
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
const TOWNS: Answer[] = [
  { id: 61, name: "Ashfern", probability: 0.505, rendered_percent: 50 },
  { id: 62, name: "Pinecrest", probability: 0.255, rendered_percent: 25 },
  { id: 63, name: "Lakeside", probability: 0.145, rendered_percent: 15 },
  { id: 64, name: "Hillside", probability: 0.095, rendered_percent: 10 },
];
/** The towns at these prices, each with the percent the server sent. */
const field = (prices: number[], sent: number[]): Answer[] =>
  prices.map((probability, i) => ({ ...[...TOWNS, { id: 65, name: "Riverton" }][i], probability, rendered_percent: sent[i] }));
/** The same from prices in cents that add up to 101, before the server shares one hundred out over them. */
const four = (cents: number[], sent: number[]) => field(cents.map((cent) => Math.round((cent / 101) * 1e8) / 1e8), sent);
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
    expect(answers.map((answer) => [answer.name, inAGroup(market(answers, BRIDGE), answer)]).sort()).toEqual([["No", "49%"], ["Yes", "51%"]]);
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

  test("in a group, the strip says what the group's row says, for its leader and for an answer the search names", () => {
    let compared = 0;
    for (let half = 85; half < 196; half += 2) {
      const [first, second] = [half / 200, Math.floor((200 - half) * 0.6) / 200];
      const third = Math.round((1 - first - second) * 1000) / 1000;
      for (const spare of [0, 1, undefined]) {
        const sent = (price: number) => (spare === undefined ? {} : { rendered_percent: Math.floor(price * 100 + 1e-9) + spare });
        const answers = [first, second, third].map((probability, i) => ({ ...TOWNS[i], rendered_percent: undefined, probability, ...sent(probability) }));
        const plain = market(answers);
        const named = market(answers, { matched_outcome: { id: 62, name: "Pinecrest", probability: second, rank: 2, entity_id: null } });
        const pairs = [[plain, answers[0]], [named, answers[0]], [named, answers[1]]] as const;
        for (const [one, answer] of pairs) {
          expect([first, spare, answer.name, strip(one, answer, true)]).toEqual([first, spare, answer.name, inAGroup(one, answer) ?? "not drawn"]);
          compared += 1;
        }
      }
    }
    expect(compared).toBe(504);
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

describe("a live price in Search", () => {
  const AT = "2097-03-01T10:00:30.000000+00:00";

  /** The card after the server's live price answers, one after another. Each prices some answers, as it was sent them. */
  const after = (served: FuturesMarket, ...sent: Answer[][]) => afterAll(served, sent.map((rows) => ({ rows })));

  /** As above, for answers that also date options they do not price, and with a price that was previewed. */
  function afterAll(served: FuturesMarket, sent: { rows: Answer[]; dates?: Record<number, string> }[], previews: MarketPreviews = {}): FuturesMarket {
    let book: SearchPriceBook = new Map();
    for (const { rows, dates } of sent) {
      const fresh = {
        items: [{
          type: "futures",
          data: {
            id: served.id, name: served.name, source: served.source, status: "open", outcome_count: served.outcome_count,
            ...(dates ? { outcome_revision_at: dates } : {}),
            ...(rows.every((row) => row.rendered_percent != null) ? { full_field_rendered: true } : {}),
            top_outcomes: rows.map((row, i) => ({ movement: null, rank: i + 1, price_revision_at: AT, ...row })),
          },
        }],
        built_at: 1,
        dispositions: { [`futures-${served.id}`]: "updated" },
      } as unknown as DiscoverPriceCards;
      book = adoptSearchPriceCards(book, [served], fresh, new Set([served.id]));
    }
    return liveSearchMarket(served, book, previews, NOW);
  }

  test("brings its own percents: the card, its strip and a group print them, as the page does", () => {
    const served = market(yesNo(0.515, 51, 49), BRIDGE);
    let compared = 0;
    for (let half = 1; half < 200; half += 2) {
      for (const spare of [0, 1]) {
        const down = Math.floor(half / 2) + spare;
        const moved = yesNo(half / 200, down, 100 - down);
        const live = after(served, moved);
        const page = onItsPage(moved, BRIDGE);
        expect([half, spare, card(live)]).toEqual([half, spare, page]);
        for (const answer of moved) {
          const said = [strip(live, answer), strip(live, answer, true), inAGroup(live, answer)];
          expect([half, spare, answer.name, ...said]).toEqual([half, spare, answer.name, ...Array(3).fill(page[answer.name])]);
        }
        compared += 1;
      }
    }
    expect(compared).toBe(200);
  });

  test("brings them for a field too, shared out of the new prices", () => {
    const now = field([0.505, 0.255, 0.24], [51, 25, 24]);
    const live = after(market(field([0.5, 0.26, 0.24], [50, 26, 24])), now);
    expect(card(live)).toEqual(onItsPage(now));
    expect(card(live)).toEqual({ Ashfern: "51%", Pinecrest: "25%", Lakeside: "24%" });
  });

  test("changes a percent whose price stayed, when another answer's price moved the shares", () => {
    const before = field([0.305, 0.25, 0.2, 0.125, 0.12], [30, 25, 20, 13, 12]);
    const now = field([0.305, 0.25, 0.2, 0.13, 0.115], [31, 25, 20, 13, 11]);
    const page = onItsPage(now);
    // A live answer prices the three likeliest. The other two keep what they had.
    const expected = { ...page, Riverton: "12%" };
    expect(expected).toEqual({ Ashfern: "31%", Pinecrest: "25%", Lakeside: "20%", Hillside: "13%", Riverton: "12%" });
    expect(card(after(market(before), now.slice(0, 3)))).toEqual(expected);
    // The same when an earlier answer had sent the old shares at the same moment.
    expect(card(after(market(before), before.slice(0, 3), now.slice(0, 3)))).toEqual(expected);
    // An answer the search names keeps its place, beside the leader's new percent.
    const named = market(before, { outcome_count: 9, matched_outcome: { id: 64, name: "Hillside", probability: 0.125, rank: 4, entity_id: null } });
    expect(matchedOutcomeDisplay(after(named, now.slice(0, 3)))).toMatchObject({
      percentText: "13%", placeText: "#4 of 9", leader: { name: "Ashfern", percentText: "31%" },
    });
  });

  test("shares one hundred on the whole card: the one answer it leaves out has the rest", () => {
    const before = four([39.5, 27.5, 25.5, 8.5], [39, 27, 25, 9]);
    const now = four([40, 27, 25.5, 8.5], [40, 27, 25, 8]);
    const page = onItsPage(now);
    expect(page).toEqual({ Ashfern: "40%", Pinecrest: "27%", Lakeside: "25%", Hillside: "8%" });
    const dates = Object.fromEntries(now.map(({ id }) => [id, AT]));
    const preview = (expiresAt: number) =>
      ({ 2114: { source: "kalshi", legs: { 61: { p: 0.42, observedAt: "2097-03-01T10:00:40.000000+00:00", expiresAt } } } }) as unknown as MarketPreviews;
    const named = { matched_outcome: { id: 64, name: "Hillside", probability: now[3].probability, rank: 4, entity_id: null } };
    const answers = { rows: now.slice(0, 3), dates };
    // The first answer after a search, one after another, and after a previewed price has run out.
    for (const live of [
      afterAll(market(before, named), [answers]),
      afterAll(market(before, named), [{ rows: before.slice(0, 3), dates }, answers]),
      afterAll(market(before, named), [answers], preview(NOW - 1)),
    ]) {
      expect(card(live)).toEqual(page);
      expect([matchedOutcomeDisplay(live)?.percentText, strip(live, now[3]), strip(live, now[3], true)]).toEqual(["8%", "8%", "8%"]);
    }
    // While a price is only previewed there is nothing to share out, and every row is rounded.
    const previewed = card(afterAll(market(before), [answers], preview(NOW + 60_000)));
    expect(previewed).toEqual({ Ashfern: "42%", Pinecrest: "27%", Lakeside: "25%", Hillside: "8%" });
    // Hillside at 8.5% has 8% of these, where its price alone would round to 9%.
    const spare = field([0.406, 0.276, 0.233, 0.085], [41, 28, 23, 8]);
    const live = after(market(field([0.4, 0.28, 0.235, 0.085], [40, 28, 24, 8])), spare.slice(0, 3));
    expect(card(live)).toEqual({ Ashfern: "41%", Pinecrest: "28%", Lakeside: "23%", Hillside: "8%" });
    expect(card(live)).toEqual(onItsPage(spare));
  });

  test("gives no rest unless the prices on the card add up to one", () => {
    const before = four([39.5, 27.5, 25.5, 8.5], [39, 27, 25, 9]);
    const now = four([44, 30, 22, 5], [44, 30, 22, 4]);
    // Hillside's own price fell too, but no answer has said so: its row goes on as it would without percents.
    expect(card(after(market(before), now.slice(0, 3))).Hillside).toBe("8%");
    const half = four([39.5, 27.5, 24.5, 9.5], [39, 27, 24, 10]);
    expect(card(after(market(half), now.slice(0, 3))).Hillside).toBe("9%");
    // Two are left out here, on the card or off it. The 9% that is left is not Hillside's alone.
    const five = field([0.39, 0.28, 0.24, 0.084, 0.006], [39, 28, 24, 8, 1]);
    for (const shown of [five, five.slice(0, 4)]) {
      const live = after(market(shown, { outcome_count: 5 }), field([0.4, 0.27, 0.24], [40, 27, 24]));
      expect(card(live).Hillside).toBe("8%");
    }
    // Nobody bids on Hillside here, so the server gives it no share: the other three have 98 between them.
    const open = field([0.54162487, 0.34603811, 0.1003009, 0.01203611], [54, 35, 10, 1]);
    const live = after(market(open), field([0.53, 0.355, 0.1], [53, 35, 10]));
    const { rendered_percent: _none, ...unbid } = { ...open[3], probability: 0.012 };
    expect(card(live)).toEqual({ Ashfern: "53%", Pinecrest: "35%", Lakeside: "10%", Hillside: "1%" });
    expect(card(live)).toEqual(onItsPage([...field([0.53, 0.355, 0.1], [53, 35, 10]), unbid]));
  });

  test("leaves no percent of an earlier answer beside those of the newest", () => {
    const before = field([0.3, 0.25, 0.165, 0.155, 0.13], [30, 25, 16, 16, 13]);
    const second = field([0.3, 0.25, 0.165, 0.175, 0.11], [30, 25, 16, 18, 11]);
    // The second answer prices Hillside in place of Lakeside, whose price has not changed since the first.
    const live = after(market(before), before.slice(0, 3), [second[0], second[1], second[3]]);
    expect(card(live)).toEqual({ Ashfern: "30%", Pinecrest: "25%", Hillside: "18%", Lakeside: "17%", Riverton: "13%" });
  });

  test("that comes without percents takes the old ones away, on every row", () => {
    const bare = yesNo(0.62);
    expect(card(after(market(yesNo(0.515, 51, 49), BRIDGE), bare))).toEqual({ Yes: "62%", No: "38%" });
    const moved = [{ ...TOWNS[0], probability: 0.515 }, TOWNS[1], TOWNS[2]].map((row) => ({ ...row, rendered_percent: null }));
    expect(card(after(market(TOWNS), moved))).toEqual({ Ashfern: "52%", Pinecrest: "26%", Lakeside: "15%", Hillside: "10%" });
  });

  test("that changes nothing leaves the card as it came, and so does one that brings percents to a card sent none", () => {
    const served = market(TOWNS);
    expect(after(served, TOWNS.slice(0, 3))).toBe(served);
    const none = market(yesNo(0.515), BRIDGE);
    expect(after(none, yesNo(0.515, 51, 49))).toBe(none);
    const lone = (probability: number): Answer[] => [{ id: 51, name: "Ashfern", probability }];
    expect(card(after(market(lone(0.97)), lone(0.991)))).toEqual(onItsPage(lone(0.991)));
  });
});
