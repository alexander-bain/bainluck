/**
 * #14341 Call 365 — A begun game whose GET /api/events/{id} already reports
 * `has_price_history: false` does not mount the win-probability chart card or its
 * loading box on first paint, eliminating the 642 pt layout collapse.
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const CARD = 'data-testid="win-probability-card"';

const BASE = {
  id: 999101,
  sport: "americanfootball_nfl",
  sport_key: "americanfootball_nfl",
  sport_title: "NFL",
  home_team: "Meadowlark Owls",
  away_team: "Redwood Stags",
  home_score: 24,
  away_score: 17,
  win_probability_sources: {},
};

const NO_HISTORY = { history: [], win_prob_history: [], espn_history: [], bookmaker_history: {} };

const WITH_HISTORY = {
  history: [
    { timestamp: "2025-09-11T20:00:00Z", home_win_probability: 0.6, away_win_probability: 0.4 },
    { timestamp: "2025-09-11T20:05:00Z", home_win_probability: 0.65, away_win_probability: 0.35 },
  ],
  win_prob_history: [],
  espn_history: [],
  bookmaker_history: {},
};

const HOUR = 3600 * 1000;
const past = () => new Date(Date.now() - 3 * HOUR).toISOString();
const future = () => new Date(Date.now() + 3 * HOUR).toISOString();

let eventPayload: unknown;
let historyPayload: unknown;
let historyLoading = false;
let historyFailure: unknown;

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const name = Array.isArray(key) ? key[0] : undefined;
    if (name === "event") {
      return { data: eventPayload, error: undefined, isLoading: false, mutate: () => undefined };
    }
    if (name === "history") {
      return {
        data: historyPayload,
        error: historyFailure,
        isLoading: historyLoading,
        mutate: () => undefined,
      };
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
  usePathname: () => "/events/999101",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "999101" }),
}));

// eslint-disable-next-line @typescript-eslint/no-var-requires
const EventDetailPage = require("@/app/events/[id]/page").default;
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { AnalyticsProvider } = require("@/components/Analytics");

function draw(): string {
  return renderToStaticMarkup(
    React.createElement(
      AnalyticsProvider,
      null,
      React.createElement(EventDetailPage, { params: { id: "999101" } }),
    ),
  );
}

describe("#14341 Call 365 — first paint follows event.has_price_history", () => {
  beforeEach(() => {
    historyLoading = false;
    historyFailure = undefined;
    historyPayload = undefined;
  });

  it("absent from first paint while history loads when has_price_history is false on a begun event", () => {
    historyLoading = true;
    for (const ev of [
      { ...BASE, status: "completed", commence_time: past(), has_price_history: false },
      { ...BASE, status: "live", commence_time: past(), has_price_history: false },
      { ...BASE, status: "scheduled", commence_time: past(), has_price_history: false },
    ]) {
      eventPayload = ev;
      const openingHtml = draw();
      expect(openingHtml).toContain("Owls");
      expect(openingHtml).not.toContain(CARD);

      historyLoading = false;
      historyPayload = NO_HISTORY;
      const settledHtml = draw();
      expect(settledHtml).toContain("Owls");
      expect(settledHtml).not.toContain(CARD);
      historyLoading = true;
      historyPayload = undefined;
    }
  });

  it("present on first paint and still (no collapse) even if history resolves empty when has_price_history is true", () => {
    eventPayload = { ...BASE, status: "completed", commence_time: past(), has_price_history: true };
    historyLoading = true;
    historyPayload = undefined;
    const openingHtml = draw();
    expect(openingHtml).toContain("Owls");
    expect(openingHtml).toContain(CARD);

    historyLoading = false;
    historyPayload = WITH_HISTORY;
    const settledHtml = draw();
    expect(settledHtml).toContain("Owls");
    expect(settledHtml).toContain(CARD);

    historyPayload = NO_HISTORY;
    const emptySettledHtml = draw();
    expect(emptySettledHtml).toContain("Owls");
    expect(emptySettledHtml).toContain(CARD);
  });

  it("keeps pregame card on an upcoming event even when has_price_history is false", () => {
    eventPayload = {
      ...BASE,
      home_score: null,
      away_score: null,
      status: "scheduled",
      commence_time: future(),
      has_price_history: false,
    };
    historyLoading = true;
    const openingHtml = draw();
    expect(openingHtml).toContain("Owls");
    expect(openingHtml).toContain(CARD);
  });
});
