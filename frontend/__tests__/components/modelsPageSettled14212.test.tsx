/**
 * #14212 (Part 1 / 5c jump) — Settled games on /events/[id]/models do not print
 * open-game percentages beside models or sources.
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const NOW = Date.parse("2026-12-02T02:55:00.000Z");
const hoursAgo = (h: number) => new Date(NOW - h * 60 * 60 * 1000).toISOString();

let mockEvent: Record<string, unknown> = {};

const HISTORY = {
  points: 120,
  win_prob_sources: {
    kalshi: {
      display_name: "Kalshi",
      type: "market",
      color: "#22c55e",
      snapshot_count: 175,
    },
    polymarket: {
      display_name: "Polymarket",
      type: "market",
      color: "#3b82f6",
      snapshot_count: 206,
    },
    espn: {
      display_name: "ESPN",
      type: "model",
      color: "#f97316",
      snapshot_count: 101,
    },
    stat_model: {
      display_name: "Bain Luck Model",
      type: "model",
      color: "#a855f7",
      snapshot_count: 116,
    },
  },
};

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: string | null) => {
    if (key === null) return { data: undefined, error: undefined };
    return {
      data: String(key).endsWith("/history") ? HISTORY : mockEvent,
      error: undefined,
    };
  },
}));

jest.mock("@/lib/api", () => ({
  fetchEvent: jest.fn(),
  fetchEventHistory: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

import ModelsPage from "@/app/events/[id]/models/page";

function makeEvent(status: string, bettingProb = 0.0, espnProb = 0.001, statProb = 0.001) {
  return {
    id: 15356451,
    home_team: "Dallas Mavericks",
    away_team: "Boston Celtics",
    status,
    current_odds: { home_probability: bettingProb },
    win_probability_sources: {
      betting: {
        value: bettingProb,
        display_name: "Betting Odds",
        type: "market",
        color: "#111827",
        updated_at: hoursAgo(23),
      },
      kalshi: {
        value: null,
        display_name: "Kalshi",
        type: "market",
        color: "#22c55e",
      },
      polymarket: {
        value: null,
        display_name: "Polymarket",
        type: "market",
        color: "#3b82f6",
      },
      espn: {
        value: espnProb,
        display_name: "ESPN",
        type: "model",
        color: "#f97316",
        updated_at: hoursAgo(23),
      },
      stat_model: {
        value: statProb,
        display_name: "Bain Luck Model",
        type: "model",
        color: "#a855f7",
        updated_at: hoursAgo(23),
      },
    },
  };
}

function renderModels(event: Record<string, unknown>): string {
  mockEvent = event;
  jest.useFakeTimers().setSystemTime(NOW);
  try {
    return renderToStaticMarkup(
      React.createElement(ModelsPage, { params: { id: "15356451" } }),
    );
  } finally {
    jest.useRealTimers();
  }
}

function cardSources(html: string): string[] {
  return [...html.matchAll(/data-testid="model-source-card" data-source="([^"]+)"/g)].map(
    (m) => m[1],
  );
}

function countTestId(html: string, testId: string): number {
  return [...html.matchAll(new RegExp(`data-testid="${testId}"`, "g"))].length;
}

describe("#14212 Part 1 — settled games omit open-game model percentages", () => {
  it("hides 0.0% / 0.1% live-pct badges, ages, and stale flags on the completed 15356451 specimen", () => {
    const html = renderModels(makeEvent("completed", 0.0, 0.001, 0.001));
    const sources = cardSources(html);

    expect(sources).toEqual(
      expect.arrayContaining(["betting", "kalshi", "polymarket", "espn", "stat_model"]),
    );
    expect(sources).toHaveLength(5);

    expect(countTestId(html, "model-source-live-pct")).toBe(0);
    expect(countTestId(html, "model-source-age")).toBe(0);
    expect(html).not.toContain("0.0%");
    expect(html).not.toContain("0.1%");

    for (const s of sources) {
      expect(html).toContain(`data-testid="model-source-card" data-source="${s}" data-source-stale="false"`);
    }
  });

  it.each(["closed", "settled", "final", "resolved"])(
    "omits open-game percentages when status is settled (%s)",
    (status) => {
      const html = renderModels(makeEvent(status, 0.42, 0.44, 0.41));
      const sources = cardSources(html);
      expect(sources.length).toBeGreaterThan(0);
      expect(countTestId(html, "model-source-live-pct")).toBe(0);
      expect(html).not.toContain("42.0%");
      expect(html).not.toContain("44.0%");
      expect(html).not.toContain("41.0%");
    },
  );

  it.each(["live", "scheduled"])(
    "control: still renders source percentages when status is open (%s)",
    (status) => {
      const html = renderModels(makeEvent(status, 0.58, 0.612, 0.55));
      const sources = cardSources(html);
      expect(sources).toHaveLength(5);
      expect(countTestId(html, "model-source-live-pct")).toBe(3);
      expect(html).toContain("58.0%");
      expect(html).toContain("61.2%");
    },
  );
});
