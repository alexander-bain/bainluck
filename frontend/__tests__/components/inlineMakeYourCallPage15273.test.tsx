/** @jest-environment jsdom */
// Where the game page asks for a reader's own chance, every state in which it doesn't, and the number
// it compares a call with (#15273). The lazy chart parts are stubbed out, so that everything under the
// chart is in place at once.
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let mockEventPayload: unknown;
let mockQuery = "";
const mockMarkets = {
  event_id: 7701, totals: [], team_totals: [], spreads: [], period_markets: [], other: [], matchups: [], player_props: [],
};
jest.mock("@/lib/preloadDynamic", () => ({ __esModule: true, preloadableDynamic: () => () => null }));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => ({
    data: Array.isArray(key) && key[0] === "event" ? mockEventPayload : undefined,
    error: undefined,
    isLoading: false,
    mutate: () => undefined,
  }),
}));
jest.mock("@/hooks/useGameMarketsStream", () => ({
  useGameMarketsStream: () => ({ data: mockMarkets, connected: false }),
}));
jest.mock("@/hooks", () => ({
  ...jest.requireActual("@/hooks"),
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
  usePinnedEvents: () => ({ isPinned: () => false, togglePin: () => undefined, isMaxReached: false }),
}));
jest.mock("@/hooks/useLiveEventStream", () => ({
  ...jest.requireActual("@/hooks/useLiveEventStream"),
  __esModule: true,
  useLiveEventStream: () => ({ frame: null, connected: false }),
}));
jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/events/7701",
  useSearchParams: () => new URLSearchParams(mockQuery),
  useParams: () => ({ id: "7701" }),
}));

import EventDetailPage from "@/app/events/[id]/page";
import { AnalyticsProvider } from "@/components/Analytics";

const CARD = 'data-testid="inline-make-your-call"';

describe("a reader's own chance on the real game page", () => {
  const GAME = {
    id: 7701,
    sport: "basketball_nba",
    sport_name: "NBA",
    home_team: "Redwood Stags",
    away_team: "Meadowlark Owls",
    commence_time: "2024-07-16T02:00:00Z",
    status: "scheduled",
    hero_probability: 0.61,
    hero_probability_away: 0.39,
    hero_probability_source: "blend",
    hero_probability_observed_at: "2024-07-15T18:59:00Z",
    win_probability_sources: { betting: { value: 0.61, display_name: "Sportsbooks", type: "betting", color: "" } },
    current_odds: {
      home_probability: 0.58, away_probability: 0.42, home_rendered_percent: 58, away_rendered_percent: 42, bookmaker_count: 8,
    },
    opening_odds: { home_probability: 0.55, away_probability: 0.45 },
    home_team_data: { name: "Redwood Stags", abbreviation: "STG" },
    away_team_data: { name: "Meadowlark Owls", abbreviation: "OWL" },
  };
  const LIVE = { status: "live", commence_time: "2024-07-15T18:00:00Z", home_score: 48, away_score: 44 };

  let root: Root;
  let host: HTMLDivElement;

  const page = (over: Record<string, unknown> = {}): string => {
    mockEventPayload = { ...GAME, ...over };
    act(() => root.render(
      <AnalyticsProvider>
        <EventDetailPage params={{ id: "7701" }} />
      </AnalyticsProvider>,
    ));
    return host.innerHTML;
  };
  const text = (selector: string) => host.querySelector(selector)?.textContent ?? null;
  const tap = (testId: string) => act(() => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`)!.click());

  beforeEach(() => {
    window.localStorage.clear();
    mockQuery = "";
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    jest.useFakeTimers({
      now: new Date("2024-07-15T19:00:00Z"),
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
    });
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    jest.useRealTimers();
  });

  it.each([
    ["before the start", {}],
    ["during play", LIVE],
  ])("asks about the home team %s, last under the chart", (_, over) => {
    const html = page(over);
    const at = html.indexOf(CARD);
    const asked = html.slice(at, html.indexOf("</section>", at));
    expect(asked).toMatch(/<h2[^>]*>What chance would you give Redwood Stags\?<\/h2>/);
    expect(asked.match(/<button/g)).toHaveLength(5);
    expect(at).toBeGreaterThan(html.indexOf('data-testid="win-probability-card"'));
    expect(at).toBeGreaterThan(html.indexOf('data-testid="event-featured-projection"'));
    // Nothing of the page's first column comes after it.
    const after = html.slice(html.indexOf("</section>", at) + "</section>".length);
    expect(after.slice(0, after.indexOf('data-testid="event-side-column"'))).toMatch(/^(?:<\/div>)+<div[^>]*$/);
    expect(html).not.toContain('href="/guess/start"');
  });

  it.each([
    ["finished", { status: "completed", home_score: 101, away_score: 99 }],
    ["closed", { status: "closed" }],
    ["suspended", { ...LIVE, status: "suspended" }],
    ["long past its start with no word", { commence_time: "2024-07-14T02:00:00Z" }],
    ["postponed before its start", { espn: { period: "Postponed" } }],
    ["canceled before its start", { espn: { period: "Canceled" } }],
    ["void", { venue_closed_no_winner: true }],
    ["decided already, with no final score here yet", { ...LIVE, venue_settled: true, venue_settled_result: "Redwood Stags" }],
    ["a sport with a draw", { sport: "soccer_epl", sport_name: "EPL" }],
    ["holding only its opening number", { hero_probability_source: "opening" }],
    ["holding only sportsbook numbers", { hero_probability: null, hero_probability_away: null, hero_probability_source: null }],
  ])("asks nothing when the game is %s", (_, over) => {
    const html = page(over);
    expect(html).toContain('data-testid="event-side-column"');
    expect(html).not.toContain('data-testid="event-below-hero-placeholder"');
    expect(html).not.toContain(CARD);
    expect(host.textContent).not.toContain("couldn't be shown");
  });

  // The headline keeps tenths during play and the card doesn't. At the ends neither prints a number.
  it.each([
    ["live", 0, "<1%", "<1%"],
    ["live", 0.006, "<1%", "<1%"],
    ["live", 0.0095, "<1%", "<1%"],
    ["live", 0.5, "50.0%", "50%"],
    ["live", 0.991, ">99%", ">99%"],
    ["live", 0.996, ">99%", ">99%"],
    ["live", 1, ">99%", ">99%"],
    ["before the start", 0, "0%", "0%"],
    ["before the start", 0.006, "1%", "1%"],
    ["before the start", 0.0095, "1%", "1%"],
    ["before the start", 0.5, "50%", "50%"],
    ["before the start", 0.991, "99%", "99%"],
    ["before the start", 0.996, ">99%", ">99%"],
    ["before the start", 1, "100%", "100%"],
  ])("compares with the headline's own number: %s at %d, headline %s, card %s", (when, chance, headline, card) => {
    page({ ...(when === "live" ? LIVE : {}), hero_probability: chance, hero_probability_away: Number((1 - chance).toFixed(4)) });
    expect(text('[data-testid="headline-12472-home-row"] [data-hero-digits]')).toBe(headline);
    tap("inline-call-30");
    expect(text('[data-testid="inline-call-said"]')).toBe(`You said 30%. Bain Luck says ${card}.`);

    // And the call is still there after a reload.
    act(() => root.unmount());
    root = createRoot(host);
    page(mockEventPayload as Record<string, unknown>);
    expect(text('[data-testid="inline-call-said"]')).toBe(`You said 30%. Bain Luck says ${card}.`);
  });

  it.each([
    ["", 1, null],
    ["shared=1", 0, "/guess/start"],
    ["utm_source=share", 0, "/guess/start"],
  ])("leaves a shared link's page with its one button into the game (?%s)", (query, ours, pageButton) => {
    mockQuery = query;
    page();
    tap("inline-call-70");
    expect(text('[data-testid="inline-call-gap"]')).toBe("You're 9 points higher on Redwood Stags.");
    expect(host.querySelectorAll('[data-testid="inline-call-play"]')).toHaveLength(ours);
    expect(text('[data-testid="inline-make-your-call"]')!.includes("Free. No account.")).toBe(ours === 1);
    expect(host.querySelector('[data-testid="shared-landing-guess-bridge"]')?.getAttribute("href") ?? null).toBe(pageButton);
  });
});
