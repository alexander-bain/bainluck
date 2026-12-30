/**
 * #13511 Item 3 — a healthy scheduled pregame game page must not false-alarm
 * "Probability may be old" against the live 120s beat when GET /api/events/{id}
 * caches scheduled payloads up to 300s and pregame sources poll slowly.
 */

import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import LiveAgeStamp, {
  PREGAME_PRICE_STALE_AFTER_S,
  heroFactIsStale,
  heroStampIsStale,
} from "@/components/event/LiveAgeStamp";

const MINUTE = 60 * 1000;

function offsetIso(msFromNow: number): string {
  return new Date(Date.now() + msFromNow).toISOString();
}

function pregameEvent(over: Record<string, unknown> = {}) {
  return {
    id: 14792841,
    sport_key: "americanfootball_ncaaf",
    sport_title: "NCAAF",
    home_team: "Ohio State Buckeyes",
    away_team: "Michigan Wolverines",
    home_score: null,
    away_score: null,
    status: "scheduled",
    commence_time: offsetIso(102 * MINUTE),
    hero_probability: 0.785,
    hero_probability_away: 0.215,
    hero_probability_source: "blend",
    win_probability_sources: {
      polymarket: {
        value: 0.785,
        display_name: "Polymarket",
        type: "market",
        color: "#3b82f6",
        updated_at: offsetIso(-5 * MINUTE),
      },
    },
    ...over,
  };
}

let eventPayload: unknown;
let historyPayload: unknown;
let eventErrorValue: unknown = undefined;
let streamConnected = true;
let streamStatus: string | undefined = "open";

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const isEvent = Array.isArray(key) && key[0] === "event";
    const isHistory = Array.isArray(key) && key[0] === "history";
    return {
      data: isEvent ? eventPayload : isHistory ? historyPayload : undefined,
      error: isEvent ? eventErrorValue : undefined,
      isLoading: false,
      mutate: () => undefined,
    };
  },
}));

jest.mock("@/hooks", () => ({
  ...jest.requireActual("@/hooks"),
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
  usePinnedEvents: () => ({
    isPinned: () => false,
    togglePin: () => undefined,
    isMaxReached: false,
  }),
}));

jest.mock("@/hooks/useLiveEventStream", () => ({
  __esModule: true,
  useLiveEventStream: () => ({
    frame: null,
    connected: streamConnected,
    chartPoints: [],
    status: streamStatus,
  }),
}));

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/events/14792841",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: "14792841" }),
}));

// eslint-disable-next-line @typescript-eslint/no-var-requires
const EventDetailPage = require("@/app/events/[id]/page").default;
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { AnalyticsProvider } = require("@/components/Analytics");

const STATUS_RE = /data-testid="live-connection-status" data-status="([^"]*)"/;

function drawPageHtml(opts: {
  event?: Record<string, unknown>;
  connected?: boolean;
  status?: string;
  error?: unknown;
  emptyHistory?: boolean;
} = {}): string {
  streamConnected = opts.connected ?? true;
  streamStatus = opts.status ?? "open";
  eventPayload = pregameEvent(opts.event);
  eventErrorValue = opts.error;
  historyPayload = {
    history: opts.emptyHistory
      ? []
      : [
          { timestamp: offsetIso(-120 * MINUTE), home_probability: 0.77, away_probability: 0.23 },
          { timestamp: offsetIso(-5 * MINUTE), home_probability: 0.785, away_probability: 0.215 },
        ],
    bookmaker_history: {},
    aggregate_line: [],
  };
  return renderToStaticMarkup(
    React.createElement(
      AnalyticsProvider,
      null,
      React.createElement(EventDetailPage, { params: { id: "14792841" } }),
    ),
  );
}

function drawStatus(opts: {
  event?: Record<string, unknown>;
  connected?: boolean;
  status?: string;
  error?: unknown;
  emptyHistory?: boolean;
} = {}): string | null {
  return drawPageHtml(opts).match(STATUS_RE)?.[1] ?? null;
}

function executableSource(filePath: string): string {
  return fs
    .readFileSync(filePath, "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, " ")
    .split("\n")
    .map((line) => line.replace(/(^|\s)\/\/.*$/, "$1"))
    .join("\n");
}

describe("#13511 heroFactIsStale / heroStampIsStale pregame boundary", () => {
  it("uses 3600s for price when pregame is true and keeps 120s otherwise", () => {
    expect(PREGAME_PRICE_STALE_AFTER_S).toBe(3600);
    expect(heroFactIsStale(121, "price", { pregame: true })).toBe(false);
    expect(heroFactIsStale(274, "price", { pregame: true })).toBe(false);
    expect(heroFactIsStale(300, "price", { pregame: true })).toBe(false);
    expect(heroFactIsStale(3600, "price", { pregame: true })).toBe(false);
    expect(heroFactIsStale(3601, "price", { pregame: true })).toBe(true);

    expect(heroFactIsStale(120, "price", { pregame: false })).toBe(false);
    expect(heroFactIsStale(121, "price", { pregame: false })).toBe(true);
    expect(heroFactIsStale(121, "price")).toBe(true);
  });

  it("keeps score staleness at 300s regardless of pregame flag", () => {
    expect(heroFactIsStale(300, "score", { pregame: true })).toBe(false);
    expect(heroFactIsStale(301, "score", { pregame: true })).toBe(true);
    expect(heroStampIsStale(offsetIso(-5 * MINUTE), "price", { pregame: true })).toBe(false);
    expect(heroStampIsStale(offsetIso(-70 * MINUTE), "price", { pregame: true })).toBe(true);
  });
});

describe("#13511 LiveAgeStamp header badge pregame presentation and wiring", () => {
  it("renders fresh green presentation at 5m and stale presentation at 61m when pregame=true", () => {
    const freshBadge = renderToStaticMarkup(
      React.createElement(LiveAgeStamp, {
        updatedAt: offsetIso(-5 * MINUTE),
        oldestFact: "price",
        connected: true,
        showLiveLabel: false,
        pregame: true,
      }),
    );
    expect(freshBadge).toContain('aria-label="Updated 5m ago."');
    expect(freshBadge).toContain("bg-emerald-500/15");
    expect(freshBadge).not.toContain("Waiting for a fresh probability");
    expect(freshBadge).not.toContain("bg-surface-muted");

    const staleBadge = renderToStaticMarkup(
      React.createElement(LiveAgeStamp, {
        updatedAt: offsetIso(-61 * MINUTE),
        oldestFact: "price",
        connected: true,
        showLiveLabel: false,
        pregame: true,
      }),
    );
    expect(staleBadge).toContain("Waiting for a fresh probability");
    expect(staleBadge).toContain("bg-surface-muted");
    expect(staleBadge).not.toContain("bg-emerald-500/15");
  });

  it("wires pregame={isHealthyPregame} onto the single <LiveAgeStamp> call in app/events/[id]/page.tsx", () => {
    const code = executableSource(
      path.resolve(__dirname, "../app/events/[id]/page.tsx"),
    );
    expect(code).toMatch(/<LiveAgeStamp\b[\s\S]*?pregame=\{isHealthyPregame\}/);
  });
});

describe("#13511 game page chart status and header badge on pregame scheduled events", () => {
  it("keeps Connected · waiting when a scheduled pregame detail is 5m old within the cache TTL", () => {
    expect(drawStatus()).toBe("Connected · waiting");
  });

  it("warns Probability may be old once pregame sources exceed 60m", () => {
    expect(
      drawStatus({
        event: {
          win_probability_sources: {
            polymarket: {
              value: 0.785,
              display_name: "Polymarket",
              type: "market",
              color: "#3b82f6",
              updated_at: offsetIso(-61 * MINUTE),
            },
          },
        },
      }),
    ).toBe("Probability may be old");
  });

  it("keeps the strict 120s warning when a scheduled game has passed kickoff (!hasStarted seam)", () => {
    expect(
      drawStatus({
        event: {
          status: "scheduled",
          commence_time: offsetIso(-1 * MINUTE),
        },
      }),
    ).toBe("Probability may be old");

    const chartlessHtml = drawPageHtml({
      event: {
        status: "scheduled",
        commence_time: offsetIso(-1 * MINUTE),
      },
      emptyHistory: true,
    });
    expect(chartlessHtml).toContain("Waiting for a fresh probability");
  });

  it("keeps the strict 120s warning when a game is suspended before kickoff (!isSuspended seam)", () => {
    expect(
      drawStatus({
        event: {
          status: "suspended",
          commence_time: offsetIso(102 * MINUTE),
        },
      }),
    ).toBe("Probability may be old");

    const chartlessHtml = drawPageHtml({
      event: {
        status: "suspended",
        commence_time: offsetIso(102 * MINUTE),
      },
      emptyHistory: true,
    });
    expect(chartlessHtml).toContain("Waiting for a fresh probability");
  });

  it("keeps the strict 120s warning when the game is live", () => {
    expect(
      drawStatus({
        event: {
          status: "live",
          commence_time: offsetIso(-30 * MINUTE),
        },
      }),
    ).toBe("Probability may be old");
  });

  it("keeps the strict 120s warning pregame when event fetches are failing (feedStalled)", () => {
    expect(
      drawStatus({
        error: new Error("Rate limit exceeded: 60/minute"),
      }),
    ).toBe("Probability may be old");
  });
});
