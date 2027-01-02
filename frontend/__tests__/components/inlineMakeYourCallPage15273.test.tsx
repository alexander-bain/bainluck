// Where the game page asks for a reader's own chance, and every state in which it doesn't (#15273).
// No window here, so the page draws as the server would, with everything under the chart in place.
import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let mockEventPayload: unknown;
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
  useGameMarketsStream: () => ({ data: undefined, connected: false }),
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
  __esModule: true,
  useLiveEventStream: () => ({ frame: null, connected: false }),
}));
jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/events/7701",
  useSearchParams: () => new URLSearchParams(),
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

  const page = (over: Record<string, unknown> = {}): string => {
    mockEventPayload = { ...GAME, ...over };
    return renderToStaticMarkup(
      <AnalyticsProvider>
        <EventDetailPage params={{ id: "7701" }} />
      </AnalyticsProvider>,
    );
  };

  beforeEach(() => {
    jest.useFakeTimers({
      now: new Date("2024-07-15T19:00:00Z"),
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
    });
  });
  afterEach(() => jest.useRealTimers());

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
    expect(html).not.toContain(CARD);
    expect(html).not.toContain("couldn&#x27;t be shown");
  });

  it("compares with the number the page itself prints", () => {
    const source = fs.readFileSync(path.join(process.cwd(), "app/events/[id]/page.tsx"), "utf8");
    expect(source.match(/<InlineMakeYourCall\b/g)).toHaveLength(1);
    expect(source).toMatch(/<FinalGameWinnerQuote [^>]*\/>\s*<InlineMakeYourCall\b/);
    expect(source).toContain("percent={homePct} printed={formatProbability(homeProb, { rendered: homePct })}");
  });
});
