/**
 * #14071: the ladder on a market's own page prints the number the top of the page prints.
 *
 * The top wears the whole percent served with an answer. The ladder below rounded the price
 * again, so on a half per cent one page said 79% and then 80% for the same answer. These draw
 * the real page. Every market here is made up.
 */
import { JSDOM } from "jsdom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let MARKET: Record<string, unknown>;
let GROUP: Record<string, unknown> | undefined;

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const name = Array.isArray(key) ? key[0] : key;
    const data = name === "futures-market" ? MARKET : name === "futures-group" ? GROUP : undefined;
    return { data, error: null, isLoading: false, mutate: () => {} };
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
/** Share's button, with the sentence the page hands it written out. */
jest.mock("@/components/PageShareControl", () => ({
  __esModule: true,
  default: ({ shareSentence }: { shareSentence: string }) => <p data-testid="shared">{shareSentence}</p>,
}));

import FuturesDetailPage from "@/app/futures/[id]/page";

const SEEN = "2097-03-01T10:00:00+00:00";

type Answer = {
  id: number;
  name: string;
  probability: number | null;
  rendered_percent?: number | null;
  is_winner?: boolean;
  resolution_source?: string | null;
};

/** The page of a made-up ladder: its answers are its rungs. */
function page(outcomes: Answer[], extra: Record<string, unknown> = {}): DocumentFragment {
  MARKET = {
    id: 2101,
    name: "How many bridges will Ashfern open in 2097?",
    status: "open",
    source: "kalshi",
    category: "entertainment",
    llm_sport_category: "entertainment",
    market_type: "quantity",
    mutually_exclusive: false,
    outcome_count: outcomes.length,
    bookmakers: [],
    outcomes: outcomes.map((answer, i) => ({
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
    ...extra,
  };
  return JSDOM.fragment(
    renderToStaticMarkup(<FuturesDetailPage params={{ id: "2101" } as never} />),
  );
}

/** What the ladder says, rung by rung: read off the screen, and checked against what is read aloud. */
function rungs(drawn: DocumentFragment): Record<string, string> {
  const said: Record<string, string> = {};
  drawn.querySelectorAll("[aria-label]").forEach((row) => {
    const aloud = /^(.+): ([<>]?\d+%)(, Won|, Lost)?$/.exec(row.getAttribute("aria-label") ?? "");
    if (!aloud) return;
    expect(row.textContent).toContain(aloud[2]);
    said[aloud[1]] = aloud[2];
  });
  return said;
}

/** The sentence that Share and Copy send from the page. */
const shared = (drawn: DocumentFragment) => drawn.querySelector('[data-testid="shared"]')?.textContent;

/** The large number, with the "<" or ">" that is drawn beside it. */
const top = (drawn: DocumentFragment) =>
  ["hero-percent-marker", "hero-percent"]
    .map((part) => drawn.querySelector(`[data-testid="${part}"]`)?.textContent ?? "")
    .join("") + "%";

beforeAll(() => {
  jest.useFakeTimers({ now: new Date("2097-03-01T10:01:00Z") });
});
afterAll(() => {
  jest.useRealTimers();
});
beforeEach(() => {
  GROUP = undefined;
});

describe("a ladder made of the market's own answers", () => {
  const SERVED: Answer[] = [
    { id: 11, name: "Above 10", probability: 0.885, rendered_percent: 88 },
    { id: 12, name: "Above 20", probability: 0.795, rendered_percent: 79 },
    { id: 13, name: "Above 30", probability: 0.62, rendered_percent: 62 },
  ];

  test("prints the percent served with each answer, as the top does", () => {
    const drawn = page(SERVED);
    expect(top(drawn)).toBe("88%");
    expect(rungs(drawn)).toEqual({ "Above 10": "88%", "Above 20": "79%", "Above 30": "62%" });
  });

  test("agrees with the top and with Share, whichever answer the server puts there", () => {
    for (const answer of SERVED) {
      const drawn = page(SERVED, { lead_outcome_id: answer.id });
      const says = `${answer.rendered_percent}%`;
      expect([answer.name, top(drawn)]).toEqual([answer.name, says]);
      expect([answer.name, rungs(drawn)[answer.name]]).toEqual([answer.name, says]);
      expect(shared(drawn)).toBe(`How many bridges will Ashfern open in 2097? ${answer.name}, ${says} chance.`);
    }
  });

  test("rounds the price when no percent was served", () => {
    const drawn = page(SERVED.map(({ rendered_percent: _served, ...answer }) => answer));
    expect(top(drawn)).toBe("89%");
    expect(rungs(drawn)).toEqual({ "Above 10": "89%", "Above 20": "80%", "Above 30": "62%" });
  });

  test("shares one hundred between two answers as the top does", () => {
    const pair: Answer[] = [
      { id: 11, name: "Above 10", probability: 0.655 },
      { id: 12, name: "Above 20", probability: 0.345 },
    ];
    expect(rungs(page(pair))).toEqual({ "Above 10": "66%", "Above 20": "34%" });
    expect(top(page(pair, { lead_outcome_id: 12 }))).toBe("34%");
  });

  test("never calls an open answer certain, whatever whole percent it was served", () => {
    const edges: Answer[] = [
      { id: 11, name: "Above 10", probability: 0.996, rendered_percent: 100 },
      { id: 12, name: "Above 20", probability: 0.5, rendered_percent: 50 },
      { id: 13, name: "Above 30", probability: 0.004, rendered_percent: 0 },
    ];
    expect(rungs(page(edges))).toEqual({ "Above 10": ">99%", "Above 20": "50%", "Above 30": "<1%" });
    expect(top(page(edges))).toBe(">99%");
    expect(top(page(edges, { lead_outcome_id: 13 }))).toBe("<1%");
  });

  test("keeps its results once it is over, not the last percent served", () => {
    const over = (id: number, name: string, is_winner: boolean, last: number): Answer => ({
      id, name, is_winner, resolution_source: "api", probability: last / 100, rendered_percent: last,
    });
    const drawn = page(
      [
        over(31, "Before April 2097", false, 12),
        over(32, "Before July 2097", true, 74),
        over(33, "Before October 2097", true, 91),
      ],
      { name: "When will the Ashfern ferry return?", status: "resolved" },
    );
    expect(rungs(drawn)).toEqual({
      "Before April 2097": "0%",
      "Before July 2097": "100%",
      "Before October 2097": "100%",
    });
  });
});

describe("a ladder made of several markets", () => {
  const rung = (outcome_id: number, value: number, probability: number) => ({
    outcome_id,
    name: `Above ${value}`,
    probability,
    threshold_value: value,
    threshold_unit: "",
    threshold_direction: "above",
    source: "kalshi",
  });

  test("prints this market's number as the top does, and rounds the other markets' prices", () => {
    GROUP = {
      group_id: "ashfern-bridges",
      group_title: "Bridges opened in Ashfern in 2097",
      markets: [],
      threshold_groups: { bridges: [rung(11, 10, 0.345), rung(21, 20, 0.195)] },
    };
    const drawn = page(
      [
        { id: 12, name: "No", probability: 0.655, rendered_percent: 66 },
        { id: 11, name: "Above 10", probability: 0.345, rendered_percent: 34 },
      ],
      { group_id: "ashfern-bridges", market_type: "claim", mutually_exclusive: true, lead_outcome_id: 11 },
    );
    expect(top(drawn)).toBe("34%");
    expect(rungs(drawn)).toEqual({ "≥ 10": "34%", "≥ 20": "20%" });
  });
});
