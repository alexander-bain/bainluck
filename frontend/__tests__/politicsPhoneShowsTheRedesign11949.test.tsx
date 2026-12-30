/** @jest-environment jsdom */

/**
 * #11949 — Politics opens on the accepted redesign on a phone; every other width
 * keeps the older page, whose hero now draws ONE bar per candidate.
 *
 * What a reader had: two venue bars laid end to end for one chance, a
 * Merged / Kalshi / Polymarket switch, and a "merged average" note. The redesign was
 * accepted for phones on Nov 9 and sat behind `?atlas=1`.
 *
 * The second half holds the redesign to the rules the older cards already obey. While
 * it was a preview it printed 42% beside 59%, "3 contenders" for a 22-way race,
 * deadlines out of date order, and numbers that named nothing. A default may not.
 *
 *   npx jest --testPathPatterns=politicsPhoneShowsTheRedesign11949
 */

import React, { act } from "react";
import { createRoot, Root } from "react-dom/client";
import type { PoliticsData, PoliticsMarketRow } from "@/lib/api";

let payload: PoliticsData;
jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: payload, error: undefined }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));
jest.mock("@/hooks/usePinnedCollection", () => ({ usePinnedCollection: () => null }));

import PoliticsPage from "@/app/politics/page";

const VENUE_WORDS = /Kalshi|Polymarket|merged average|Both sources|Cross-source|K \/ P/i;

function market(
  id: number,
  q: string,
  outcomes: [name: string, prob: number][],
  extra: Partial<PoliticsMarketRow> = {},
): PoliticsMarketRow {
  return {
    market_id: id,
    q,
    src: "kalshi",
    prob: outcomes[0][1],
    top_outcomes: outcomes.map(([name, prob]) => ({ name, prob })),
    outcome_count: outcomes.length,
    more_count: 0,
    ...extra,
  };
}

const day = (n: number) => new Date(Date.UTC(2020, 0, n)).toISOString();

/** Both venues price every candidate: the state that used to draw stacked bars. */
function raceWithTwoVenues(policy: PoliticsMarketRow[] = []): PoliticsData {
  const candidate = (name: string, party: "D" | "R", kalshi: number, poly: number, merged: number, whole: number) => ({
    name, party, kalshi, poly, merged, rendered_percent: whole, change_7d: 3.6,
    history: [{ t: day(1), p: merged - 4 }, { t: day(20), p: merged }],
  });
  return {
    total_markets: 1234,
    updated_at: day(20),
    themes: {
      presidential: {
        count: 9,
        headline_q: "Who wins the Maple Party nomination?",
        // The server's whole percent is 21 where the raw 21.6 would round to 22.
        candidates: [
          candidate("Rowan Vale", "D", 25.5, 17.7, 21.6, 21),
          candidate("Imani Brook", "R", 13.5, 17.0, 15.2, 15),
        ],
        more_count: 20,
        has_dual_source: true,
        kalshi_market_id: 101,
        poly_market_id: 102,
        side_markets: [],
      },
      congressional: {
        count: 1,
        markets: [],
        chamber_control: { senate: { market_id: 103, gop: 41.5, dem: 58.5 }, house: null },
        senate_map: { ME: 62, OH: 38 },
      },
      gubernatorial: { count: 0, markets: [] },
      policy: { count: policy.length, markets: policy },
      scotus: { count: 0, markets: [] },
      international: { count: 0, markets: [] },
      other: { count: 0, markets: [] },
    },
    cross_source: [
      {
        q: "Will the Maple bill pass?", outcome: "Yes", kalshi: 53.5, poly: 36, delta: 17.5,
        category: "policy", kalshi_market_id: 104, poly_market_id: 105,
      },
    ],
    by_source: { kalshi: 1, polymarket: 1 },
  };
}

let root: Root;
let host: HTMLDivElement;

function open(width: number, search = "", data: PoliticsData = raceWithTwoVenues()) {
  payload = data;
  window.history.replaceState(null, "", `/politics${search}`);
  window.matchMedia = ((query: string) => {
    const max = Number(/max-width:\s*(\d+)px/.exec(query)?.[1] ?? NaN);
    return { matches: width <= max, addEventListener: () => {}, removeEventListener: () => {} };
  }) as unknown as typeof window.matchMedia;
  act(() => root.render(<PoliticsPage />));
}

const all = (selector: string) => Array.from(host.querySelectorAll<HTMLElement>(selector));
const redesign = () => host.querySelector('[data-testid="politics-atlas-view"]');
const text = (el: Element | null = host) => (el?.textContent ?? "").replace(/\s+/g, " ");
const marketLinks = () => all('a[href^="/futures/"]').map((a) => a.getAttribute("href"));

/** The words of the card that links to one market. */
function card(id: number): string {
  const link = host.querySelector(`a[href="/futures/${id}"]`);
  return text(link?.closest("article, [data-testid='atlas-binary-row']") ?? null);
}

beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

describe("on a phone", () => {
  test("the redesign draws with nothing in the address: one bar per candidate and the Senate map", () => {
    open(390);
    expect(redesign()).not.toBeNull();

    const rows = all('[data-testid="atlas-field-board-row"]');
    expect(rows).toHaveLength(2);
    for (const row of rows) expect(row.querySelectorAll(".h-full")).toHaveLength(1);
    expect(text(rows[0])).toBe("DRowan Vale21%"); // the server's whole percent
    expect(text(rows[1])).toBe("RImani Brook15%");

    expect(host.querySelector('[data-testid="politics-senate-map"]')).not.toBeNull();
    expect(text()).not.toMatch(VENUE_WORDS);
  });

  test("a card opens today's market page; the unaccepted one stays behind the reader's own ?atlas=1", () => {
    open(390);
    expect(marketLinks().length).toBeGreaterThan(0);
    expect(marketLinks().join()).not.toContain("atlas");

    act(() => root.unmount());
    root = createRoot(host);
    open(390, "?atlas=1");
    expect(marketLinks().every((href) => href?.endsWith("?atlas=1"))).toBe(true);
  });

  test("?atlas=0 brings the older page back", () => {
    open(390, "?atlas=0");
    expect(redesign()).toBeNull();
    expect(all(".barRaceRow")).toHaveLength(2);
  });

  test("the trend chart follows the rule for a field of many: zero to a stepped top (202-A)", () => {
    open(390);
    const chart = host.querySelector('[data-testid="atlas-category-journey-chart"]');
    expect(text(chart)).toContain("0–25%");
    expect(text(chart)).not.toContain("100%");
  });
});

describe("on a wide screen", () => {
  test("the older page: one bar per candidate on a 0 to 100 track, one whole number, no venue switch", () => {
    open(1280);
    expect(redesign()).toBeNull();

    const rows = all(".barRaceRow");
    expect(rows).toHaveLength(2);
    expect(rows.map((r) => r.querySelector(".barWrap")!.childElementCount)).toEqual([1, 1]);
    expect(rows.map((r) => r.querySelector<HTMLElement>(".barFill")!.style.width)).toEqual(["21.6%", "15.2%"]);
    expect(rows.map((r) => text(r.querySelector(".pct")))).toEqual(["21%", "15%"]);
    expect(text(rows[0])).toContain("↑4 points");

    const hero = text(host.querySelector(".presHero"));
    expect(hero).toContain("7-day change");
    expect(hero).not.toMatch(VENUE_WORDS);
    expect(hero).not.toMatch(/Merged|Δ|\d\.\d%/);
    expect(all(".presHero button").map((b) => text(b))).toEqual(["Rankings", "Trends"]);
  });

  test("the trend line ends on the number its bar prints", () => {
    const clock = jest.spyOn(Date, "now").mockReturnValue(Date.UTC(2020, 0, 21));
    open(1280);
    act(() => all(".presHero button").find((b) => text(b) === "Trends")!.click());
    // The line ends at 21.6, which rounds to 22; the server's whole percent is 21.
    const ends = all(".presHero svg text").map(text).filter((t) => t === "21%" || t === "22%");
    expect(ends).toEqual(["21%"]);
    clock.mockRestore();
  });

  test("the spotlight and the source count are gone", () => {
    open(1280);
    expect(text()).not.toContain("Cross-source");
    expect(text()).not.toContain("Will the Maple bill pass?");
    expect(text(host.querySelector(".pageMeta"))).not.toMatch(/source/);
  });
});

describe("the redesign obeys the rules the older cards do", () => {
  test("two sides of one market are rounded together (#6778, #6766)", () => {
    open(390, "", raceWithTwoVenues([market(1, "Harbor mayor winner?", [["Ana Reed", 94.5], ["Leo Finch", 5.5]])]));
    expect(card(103)).toMatch(/Republicans41%.*Democrats59%/);
    expect(card(1)).toMatch(/Ana Reed95%Leo Finch5%/);
  });

  test("a card counts the whole race, not the three rows it was sent (#9109)", () => {
    open(390, "", raceWithTwoVenues([
      market(2, "Closest race for governor?", [["Lakeland", 14], ["Pineford", 12], ["Riverton", 10]], { more_count: 19, outcome_count: 22 }),
      market(3, "How many seats will the Maple Party win?", [["51 seats", 45], ["52 seats", 35], ["53 seats", 20]], { more_count: 9, outcome_count: 12 }),
    ]));
    expect(card(2)).toContain("22 contenders · one winner");
    expect(card(2)).toContain("19 more ›");
    expect(card(3)).toContain("12 ranges · exactly one settles");
    expect(text(redesign())).toContain("22 contenders"); // 2 candidates sent + 20 more
  });

  test("deadlines run by date, whatever number their label starts with", () => {
    open(390, "", raceWithTwoVenues([
      market(4, "When will the Harbor bill pass?", [["Before Jan 3, 2021", 10.5], ["Before Dec 12, 2020", 7.5], ["Before Oct 2, 2020", 4.5]], { mutually_exclusive: false }),
    ]));
    expect(card(4)).toMatch(/Oct 2, 2020.*Dec 12, 2020.*Jan 3, 2021/);
    // ...and a phone never cuts the date off ("Before Jan 1…").
    const names = all('[data-testid="atlas-threshold-rung"] > span:first-child');
    expect(names).toHaveLength(3);
    for (const name of names) expect(name.classList.contains("truncate")).toBe(false);
  });

  test("no number stands without a name", () => {
    open(390, "", raceWithTwoVenues([
      market(5, "Will the ferry tax be repealed?", [["No", 93]]),
      market(6, "Will the bridge open?", [["Yes", 12]]),
      market(7, "How many seats will the Maple Party win?", [["51 seats", 45], ["52 seats", 35]]),
    ]));
    expect(card(5)).toMatch(/Will the ferry tax be repealedNo93%/);
    expect(card(6)).toMatch(/Will the bridge open12%/);
    expect(card(7)).toMatch(/How many seats will the Maple Party win51 seats most likely · 45%/);
  });

  test("a pill is offered only for a section with something in it", () => {
    open(390);
    const pills = all("button.rounded-full").map((b) => text(b));
    expect(pills).toEqual(expect.arrayContaining(["All", "Presidential 2028", "Congressional"]));
    expect(pills).not.toContain("Supreme Court");
  });
});
