/** @jest-environment jsdom */

/**
 * #9470 — a game that has not started shows how old its chance is once the last
 * reading is more than a day old.
 *
 * On Dec 2 a Christmas Day game showed 52% from a reading 80 days old, and
 * nothing beside the number said so. The real game page is mounted here with a
 * fixed clock, so the page's own choice of when to pass the reading time is
 * under test too, not only the mark.
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";

import type { Event } from "@/lib/types";
import FIXTURE from "../fixtures/finalForecast11296.json";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const NOW = Date.parse("2020-12-02T19:40:00Z");
const HOUR = 60 * 60 * 1000;
const readAgo = (hours: number) => new Date(NOW - hours * HOUR).toISOString();

let eventPayload: unknown;
let marketsPayload: unknown;

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const k = Array.isArray(key) ? key[0] : null;
    const data =
      k === "event"
        ? eventPayload
        : k === "history"
          ? { aggregate_line: [], pm_spread_data: { projected_final: null } }
          : undefined;
    return { data, error: undefined, isLoading: false, mutate: () => undefined };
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
  heldFrameAfter: () => null,
  useLiveEventStream: () => ({
    frame: null,
    connected: false,
    status: "idle",
    confirmedAt: null,
    activityAt: null,
    updates: [],
  }),
}));
jest.mock("@/hooks/useGameMarketsStream", () => ({
  __esModule: true,
  useGameMarketsStream: () => ({ data: marketsPayload }),
}));
jest.mock("next/dynamic", () => ({ __esModule: true, default: () => () => null }));
jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/events/14966179",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "14966179" }),
}));

const EventDetailPage = require("@/app/events/[id]/page").default;
const { AnalyticsProvider } = require("@/components/Analytics");

const SCHEDULED = {
  status: "scheduled",
  commence_time: "2020-12-25T18:00:00+00:00",
  completed_at: null,
  started_without_result: false,
  home_team: "Harbor Lanterns",
  away_team: "Ridge Foxes",
  home_score: null,
  away_score: null,
  espn: null,
  hero_settled_result: null,
  hero_probability: 0.52,
  hero_probability_away: 0.48,
  hero_probability_source: "blend",
  current_odds: { home_probability: 0.52, away_probability: 0.48 },
};

/** Mounts the page and returns the headline's text and its age mark. */
function headline(patch: Record<string, unknown>) {
  eventPayload = {
    ...(FIXTURE as unknown as Record<string, unknown>).detail_14966179 as Event,
    ...SCHEDULED,
    ...patch,
  };
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => {
    root.render(
      <AnalyticsProvider>
        <EventDetailPage params={{ id: "14966179" }} />
      </AnalyticsProvider>,
    );
  });
  const card = container.querySelector('[data-testid="event-page-headline-199"]');
  const mark = card?.querySelector('[data-testid="price-age-mark"]') ?? null;
  const out = {
    text: card?.textContent ?? "",
    age: mark?.querySelector("span:not([aria-hidden]):not(.sr-only)")?.textContent ?? null,
    cadence: mark?.getAttribute("data-cadence") ?? null,
  };
  act(() => root.unmount());
  container.remove();
  return out;
}

beforeEach(() => {
  jest.useFakeTimers({ now: NOW });
  marketsPayload = undefined;
});
afterEach(() => {
  jest.useRealTimers();
});

describe("#9470 — the age of a chance on a game that has not started", () => {
  test("read 80 days ago: the number stays and says '80d ago'", () => {
    const h = headline({ hero_probability_observed_at: readAgo(80 * 24) });
    expect(h.text).toContain("52%");
    expect(h.age).toBe("80d ago");
    expect(h.cadence).toBe("scheduled");
  });

  test("the bound is one day, on both sides", () => {
    expect(headline({ hero_probability_observed_at: readAgo(23) }).age).toBeNull();
    expect(headline({ hero_probability_observed_at: readAgo(25) }).age).toBe("yesterday");
  });

  test("read three hours ago: nothing is added", () => {
    const h = headline({ hero_probability_observed_at: readAgo(3) });
    expect(h.text).toContain("52%");
    expect(h.age).toBeNull();
  });

  test("no reading time: no age is claimed", () => {
    expect(
      headline({ hero_probability_observed_at: null, win_probability_sources: {} }).age,
    ).toBeNull();
  });

  test("an opening line already says what it is", () => {
    const h = headline({
      hero_probability_source: "opening",
      hero_probability_observed_at: readAgo(80 * 24),
    });
    expect(h.age).toBeNull();
  });

  test("a live game and a finished game are not dated here", () => {
    const old = { hero_probability_observed_at: readAgo(80 * 24) };
    const started = { commence_time: readAgo(1), home_score: 14, away_score: 10 };
    expect(headline({ ...old, ...started, status: "live" }).age).toBeNull();
    expect(
      headline({
        ...old,
        ...started,
        status: "completed",
        completed_at: readAgo(0.5),
        hero_probability_source: "settled",
        hero_settled_result: "home",
      }).age,
    ).toBeNull();
  });

  describe("soccer, where the headline prints three chances", () => {
    const soccer = (current_odds: Record<string, number>) => ({
      sport: "soccer_epl",
      hero_probability: 0.47,
      hero_probability_away: null,
      hero_probability_observed_at: readAgo(80 * 24),
      current_odds,
    });
    const winMarketReadMinutesAgo = (minutes: number) => ({
      event_id: 14966179,
      home_team: "Harbor Lanterns",
      away_team: "Ridge Foxes",
      home_score: null,
      away_score: null,
      status: "scheduled",
      totals: [],
      player_props: [],
      other: [
        ["Harbor Lanterns", 0.47],
        ["Draw", 0.28],
        ["Ridge Foxes", 0.25],
      ].map(([outcome_name, probability]) => ({
        market_name: "Harbor Lanterns vs Ridge Foxes",
        outcome_name,
        probability,
        observed_at: readAgo(minutes / 60),
        source: "kalshi",
        _market_id: 7,
      })),
    });

    test("the game's own three numbers are dated like any other", () => {
      const h = headline(
        soccer({ home_probability: 0.47, draw_probability: 0.28, away_probability: 0.25 }),
      );
      expect(h.text).toContain("28%");
      expect(h.age).toBe("80d ago");
    });

    test("numbers from the win market, read minutes ago, do not get the blended number's age", () => {
      marketsPayload = winMarketReadMinutesAgo(5);
      const h = headline(soccer({ home_probability: 0.47, away_probability: 0.53 }));
      expect(h.text).toContain("28%");
      expect(h.age).toBeNull();
    });
  });
});
