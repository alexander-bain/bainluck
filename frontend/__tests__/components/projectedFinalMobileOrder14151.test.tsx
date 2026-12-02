/**
 * #14151 — Mobile web (< lg) places `Projected final score` immediately beneath
 * `Win Probability`, above `Game stories` (`event-side-lead`).
 *
 * Mounts the real `EventDetailPage` (`app/events/[id]/page.tsx`) with live NBA
 * event + projected final points + Game stories payload and verifies:
 * 1. Below `lg:` (where `event-featured-column` and `event-side-column` use
 *    `max-lg:contents`), sorting the visible flex sections by `max-lg:order-N`
 *    renders: `event-featured-lead` (Win Probability) -> `event-featured-projection`
 *    (Projected final score) -> `event-side-lead` (Game stories) -> `event-side-markets`.
 * 2. At `lg:` (desktop two-column grid), `event-featured-column` still holds
 *    `event-featured-lead` followed immediately by `event-featured-projection`,
 *    while `event-side-column` holds `event-side-lead`.
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const LIVE_NBA_EVENT = {
  id: 1415101,
  external_id: "nba-1415101",
  sport: "basketball_nba",
  sport_key: "basketball_nba",
  sport_title: "NBA",
  sport_name: "NBA",
  home_team: "New York Knicks",
  away_team: "Boston Celtics",
  commence_time: "2026-12-01T00:00:00Z",
  status: "live",
  home_score: 68,
  away_score: 64,
  home_team_data: { name: "New York Knicks", abbreviation: "NYK", primary_color: "#F58426" },
  away_team_data: { name: "Boston Celtics", abbreviation: "BOS", primary_color: "#007A33" },
  current_odds: {
    home_win_probability: 0.62,
    away_win_probability: 0.38,
    home_probability: 0.62,
    away_probability: 0.38,
    projected_home_score: 112.4,
    projected_away_score: 108.1,
  },
  win_probability_sources: {},
  game_nuggets: {
    surface: "game_stories_v2",
    cards: [
      {
        id: "total",
        kind: "total_band",
        title: "Projected Total",
        summary: "Around 220.5 points",
        probability: 0.55,
      },
    ],
  },
};

const LIVE_HISTORY = {
  history: [
    {
      timestamp: "2026-12-01T00:00:00Z",
      home_win_probability: 0.52,
      away_win_probability: 0.48,
      projected_home_score: 110.2,
      projected_away_score: 109.1,
    },
    {
      timestamp: "2026-12-01T00:30:00Z",
      home_win_probability: 0.62,
      away_win_probability: 0.38,
      projected_home_score: 112.4,
      projected_away_score: 108.1,
    },
  ],
  win_prob_history: [],
  espn_history: [],
  bookmaker_history: {},
  score_diff_history: [
    { timestamp: "2026-12-01T00:00:00Z", home_score: 0, away_score: 0, spread: -1.1 },
    { timestamp: "2026-12-01T00:30:00Z", home_score: 68, away_score: 64, spread: -4.3 },
  ],
};

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const name = Array.isArray(key) ? key[0] : undefined;
    if (name === "event") {
      return { data: LIVE_NBA_EVENT, error: undefined, isLoading: false, mutate: () => undefined };
    }
    if (name === "history") {
      return { data: LIVE_HISTORY, error: undefined, isLoading: false, mutate: () => undefined };
    }
    return { data: undefined, error: undefined, isLoading: false, mutate: () => undefined };
  },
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
  usePathname: () => "/events/1415101",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "1415101" }),
}));

// eslint-disable-next-line @typescript-eslint/no-var-requires
const EventDetailPage = require("@/app/events/[id]/page").default;
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { AnalyticsProvider } = require("@/components/Analytics");

function extractOrderForTestId(html: string, testId: string): number {
  const esc = testId.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = html.match(new RegExp(`<div[^>]*data-testid="${esc}"[^>]*>`, "i"));
  if (!match) {
    throw new Error(`Missing container with data-testid="${testId}"`);
  }
  const classMatch = match[0].match(/class="([^"]*)"/i);
  const classAttr = classMatch ? classMatch[1] : "";
  const orderMatch = classAttr.match(/\bmax-lg:order-(\d+)\b/);
  if (!orderMatch) {
    throw new Error(`Container ${testId} missing max-lg:order-N class in "${classAttr}"`);
  }
  return Number(orderMatch[1]);
}

describe("#14151 — Mobile web section order puts Projected final score directly beneath Win Probability", () => {
  it("renders event-featured-projection before event-side-lead on < lg and keeps desktop column structure intact", () => {
    const html = renderToStaticMarkup(
      React.createElement(
        AnalyticsProvider,
        null,
        React.createElement(EventDetailPage, { params: { id: "1415101" } }),
      ),
    );

    // Proof the real page rendered with Win Probability and the two columns
    expect(html).toContain('data-testid="event-desktop-two-col-shell"');
    expect(html).toContain('data-testid="win-probability-card"');
    expect(html).toContain('data-testid="event-featured-column"');
    expect(html).toContain('data-testid="event-side-column"');

    // Mobile (< lg) flex order via `max-lg:contents` + `max-lg:order-N`:
    const sections = [
      { id: "event-featured-lead", order: extractOrderForTestId(html, "event-featured-lead") },
      { id: "event-featured-projection", order: extractOrderForTestId(html, "event-featured-projection") },
      { id: "event-side-lead", order: extractOrderForTestId(html, "event-side-lead") },
      { id: "event-side-markets", order: extractOrderForTestId(html, "event-side-markets") },
    ];
    const orderedIds = [...sections].sort((a, b) => a.order - b.order).map((s) => s.id);
    expect(orderedIds).toEqual([
      "event-featured-lead",
      "event-featured-projection",
      "event-side-lead",
      "event-side-markets",
    ]);

    // Desktop (`lg:`) DOM structure keeps Win Probability followed directly by Projected final score
    // inside `event-featured-column`, and `event-side-lead` inside `event-side-column`.
    const featuredColIdx = html.indexOf('data-testid="event-featured-column"');
    const featuredLeadIdx = html.indexOf('data-testid="event-featured-lead"');
    const winProbCardIdx = html.indexOf('data-testid="win-probability-card"');
    const featuredProjIdx = html.indexOf('data-testid="event-featured-projection"');
    const sideColIdx = html.indexOf('data-testid="event-side-column"');
    const sideLeadIdx = html.indexOf('data-testid="event-side-lead"');

    expect(featuredColIdx).toBeGreaterThan(-1);
    expect(featuredLeadIdx).toBeGreaterThan(featuredColIdx);
    expect(winProbCardIdx).toBeGreaterThan(featuredLeadIdx);
    expect(featuredProjIdx).toBeGreaterThan(winProbCardIdx);
    expect(sideColIdx).toBeGreaterThan(featuredProjIdx);
    expect(sideLeadIdx).toBeGreaterThan(sideColIdx);
  });
});
