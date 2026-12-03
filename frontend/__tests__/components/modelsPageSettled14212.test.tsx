/**
 * #14212 (Part 1 / 5c jump) — Settled games on /events/[id]/models do not print
 * open-game percentages beside models or sources.
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const NOW = Date.parse("2026-12-02T02:55:00.000Z");
const hoursAgo = (h: number) => new Date(NOW - h * 60 * 60 * 1000).toISOString();

let mockEvent: Record<string, unknown> = {};
let mockHistoryOverride: Record<string, unknown> | null = null;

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
    const hist = mockHistoryOverride ?? HISTORY;
    return {
      data: String(key).endsWith("/history") || String(key).includes("/history?") ? hist : mockEvent,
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
      expect(html).not.toContain("Why show multiple sources?");
      expect(html).toContain("58.0%");
      expect(html).toContain("61.2%");
    },
  );
});

describe("#14212 Part 2 — /events/[id]/models omits methodology, formulas, and gambling jargon", () => {
  afterEach(() => {
    mockHistoryOverride = null;
  });

  const JARGON_HISTORY = {
    points: 40,
    history: Array.from({ length: 40 }, (_, i) => ({
      timestamp: hoursAgo(40 - i),
      home_probability: 0.55,
    })),
    win_prob_history: {
      kalshi: Array.from({ length: 40 }, (_, i) => ({
        timestamp: hoursAgo(40 - i),
        home_probability: 0.56,
      })),
    },
    win_prob_sources: {
      betting: {
        display_name: "Betting Odds",
        type: "market",
        color: "#374151",
        description:
          "Consensus win probability derived from sportsbook moneyline odds.",
        methodology:
          "Moneyline odds from each sportsbook are converted to implied probabilities, then the vig (overround) is removed.",
        attribution_url: "https://the-odds-api.com",
        attribution_name: "The Odds API",
        snapshot_count: 40,
      },
      kalshi: {
        display_name: "Kalshi",
        type: "market",
        color: "#22c55e",
        description:
          "Kalshi odds represent the consensus of market participants betting on game outcomes.",
        methodology:
          "The midpoint of the bid/ask spread for the 'Yes' contract on the game outcome market. Kalshi contracts settle at $1 if the event occurs and $0 otherwise, so the price directly represents implied probability.",
        attribution_url: "https://kalshi.com",
        attribution_name: "Kalshi",
        snapshot_count: 40,
      },
      polymarket: {
        display_name: "Polymarket",
        type: "market",
        color: "#3b82f6",
        description:
          "Polymarket prices reflect the consensus of thousands of traders betting real money.",
        methodology:
          "The outcome price from Polymarket's CLOB. Prices range from $0.00 to $1.00.",
        attribution_url: "https://polymarket.com",
        attribution_name: "Polymarket",
        snapshot_count: 25,
      },
      espn: {
        display_name: "ESPN",
        type: "model",
        color: "#f97316",
        description: "ESPN proprietary model.",
        methodology: "Methodology is not publicly documented.",
        attribution_url: "https://www.espn.com",
        attribution_name: "ESPN",
        snapshot_count: 15,
      },
      stat_model: {
        display_name: "Bain Luck Model",
        type: "model",
        color: "#8b5cf6",
        description:
          "Clock sports use a normal distribution model inspired by nflfastR.",
        methodology:
          "Clock sports: Based on Hal Stern's research. Final margin modeled as N(score_diff + spread * remaining_fraction, base_std). Baseball uses Poisson(runs_per_half_inning * half_innings_remaining).",
        attribution_url: "https://www.pro-football-reference.com/about/win_prob.htm",
        attribution_name: "nflfastR / PFR methodology",
        snapshot_count: 30,
      },
    },
  };

  const FORBIDDEN = [
    "Methodology",
    "Why show multiple sources?",
    "Hal Stern",
    "Poisson",
    "score_diff",
    "overround",
    "bid",
    "ask",
    "contract",
    "price",
    "$1",
    "$0",
    "$0.00",
    "$1.00",
  ];

  it.each(["live", "completed"] as const)(
    "strips every methodology, formula, jargon, and footer string on %s games while keeping source names, links, chart keys, and open numbers",
    (status) => {
      mockHistoryOverride = JARGON_HISTORY;
      const html = renderModels(makeEvent(status, 0.62, 0.59, 0.61));
      const text = html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

      for (const term of FORBIDDEN) {
        expect(text).not.toContain(term);
      }

      expect(html).toContain("Betting Odds");
      expect(html).toContain("The Odds API");
      expect(html).toContain("Kalshi");
      expect(html).toContain("Polymarket");
      expect(html).toContain("ESPN");
      expect(html).toContain("Bain Luck Model");
      expect(html).toContain("Shown as this line on the chart");

      if (status === "live") {
        expect(html).toContain("62.0%");
        expect(html).toContain("59.0%");
      } else {
        expect(countTestId(html, "model-source-live-pct")).toBe(0);
      }
    },
  );

  it("legacy FALLBACK_SOURCES render cleanly without methodology paragraphs or footer", () => {
    mockHistoryOverride = {
      points: 0,
      win_prob_sources: {},
      espn_history: [{ timestamp: hoursAgo(2), home_probability: 0.54 }],
    };
    const html = renderModels({
      id: 15356451,
      home_team: "Dallas Mavericks",
      away_team: "Boston Celtics",
      status: "live",
      current_odds: { home_probability: 0.55 },
      espn: { win_probability: 0.54 },
    });
    const text = html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
    for (const term of FORBIDDEN) {
      expect(text).not.toContain(term);
    }
    expect(html).toContain("Betting Odds");
    expect(html).toContain("ESPN");
    expect(html).toContain("55.0%");
    expect(html).toContain("54.0%");
  });
});
