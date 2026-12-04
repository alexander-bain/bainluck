/**
 * @jest-environment jsdom
 */
/**
 * #13426 / #13963 — Finished golf tournament pages must keep blended timelines
 * older than 24 hours across `GolfWinnerEvolutionChart`,
 * `categories/golf/tournaments/[slug]/page.tsx`, and
 * `sport/[sport]/[league]/[slug]/page.tsx`.
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import type { ProbabilityTimelineResponse } from "@/lib/types";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let mockParams: Record<string, string> = { slug: "the-masters" };

const mockFetchTournamentTimeline = jest.fn();
const mockFetchFuturesHistory = jest.fn();
const mockFetchGolfTournament = jest.fn();
const mockFetchGolfLeaderboard = jest.fn();
const mockFetchSportHierarchyDetail = jest.fn();

const evolutionCalls: Array<{
  marketId: number;
  golfTournamentSlug?: string | null;
  golfTournamentSettled?: boolean;
}> = [];

jest.mock("next/navigation", () => ({
  __esModule: true,
  useParams: () => mockParams,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/categories/golf/tournaments/the-masters",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("next/link", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) =>
      ReactLib.createElement("a", { href, ...props }, children),
  };
});

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

jest.mock("@/components/EvolutionView", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    EvolutionView: (props: {
      marketId: number;
      golfTournamentSlug?: string | null;
      golfTournamentSettled?: boolean;
    }) => {
      evolutionCalls.push({
        marketId: props.marketId,
        golfTournamentSlug: props.golfTournamentSlug,
        golfTournamentSettled: props.golfTournamentSettled,
      });
      return ReactLib.createElement("div", {
        "data-testid": "mock-evolution-view",
        "data-slug": props.golfTournamentSlug ?? "",
        "data-settled": String(Boolean(props.golfTournamentSettled)),
        "data-market": String(props.marketId),
      });
    },
  };
});

jest.mock("@/components/golf/GolferRow", () => ({
  __esModule: true,
  GolfOverflowRows: () => null,
}));

jest.mock("@/lib/api", () => {
  const actual = jest.requireActual("@/lib/api");
  return {
    ...actual,
    fetchGolfTournamentProbabilityTimeline: (...args: unknown[]) =>
      mockFetchTournamentTimeline(...args),
    fetchFuturesHistory: (...args: unknown[]) => mockFetchFuturesHistory(...args),
    fetchGolfTournament: (...args: unknown[]) => mockFetchGolfTournament(...args),
    fetchGolfLeaderboard: (...args: unknown[]) => mockFetchGolfLeaderboard(...args),
    fetchSportHierarchyDetail: (...args: unknown[]) =>
      mockFetchSportHierarchyDetail(...args),
  };
});

import { EvolutionViewWithFallback as GolfWinnerEvolutionViewWithFallback } from "@/components/golf/GolfWinnerEvolutionChart";
import GolfTournamentPage from "@/app/categories/golf/tournaments/[slug]/page";
import SportEventDetailPage from "@/app/sport/[sport]/[league]/[slug]/page";

const HOUR = 3_600_000;
const SIX_MONTHS_MS = 180 * 24 * HOUR;

function oldSettledBlendedPayload(
  slug = "the-masters",
  ageMs = SIX_MONTHS_MS,
): ProbabilityTimelineResponse {
  const now = Date.now();
  return {
    market_id: 72106000,
    market_name: `${slug} - Winner`,
    sport_category: "golf",
    source: "blend",
    sources: ["datagolf", "polymarket"],
    hours: 168,
    top: 20,
    bucket_seconds: 900,
    timeline: [
      {
        timestamp: new Date(now - ageMs - 24 * HOUR).toISOString(),
        outcomes: { "Scottie Scheffler": 0.42, "Rory McIlroy": 0.14, Field: 0.44 },
      },
      {
        timestamp: new Date(now - ageMs).toISOString(),
        outcomes: { "Scottie Scheffler": 1.0, "Rory McIlroy": 0.0, Field: 0.0 },
      },
    ],
    outcomes: [
      { id: 1, name: "Scottie Scheffler", current_probability: 1.0, rank: 1 },
      { id: 2, name: "Rory McIlroy", current_probability: 0.0, rank: 2 },
      { id: null, name: "Field", current_probability: 0.0 },
    ],
  };
}

function completedTournamentDetail(options: { includeMarkets: boolean }) {
  const endMs = Date.now() - SIX_MONTHS_MS;
  const startMs = endMs - 3 * 24 * HOUR;
  return {
    tournament: {
      key: "masters",
      name: "The Masters",
      slug: "the-masters",
      is_major: true,
      tour: "PGA",
      tour_label: "PGA Tour",
      start_date: new Date(startMs).toISOString(),
      end_date: new Date(endMs).toISOString(),
      venue: "Augusta National Golf Club",
      location: "Augusta, GA",
      schedule_status: "completed",
      market_ids: [72106000],
      champion: "Scottie Scheffler",
    },
    golfers: [
      {
        name: "Scottie Scheffler",
        probability: 1.0,
        rank: 1,
        movement_24h: 0,
        american_odds: null,
        opening_probability: 0.22,
        sources: { polymarket: { probability: 1.0, market_id: 72106000 } },
      },
    ],
    markets: options.includeMarkets
      ? [
          { type: "winner", market_ids: [72106000], market_name: "The Masters - Winner" },
          { type: "top_5", market_ids: [72106001], market_name: "The Masters - Top 5" },
        ]
      : [],
    evolution_market_id: options.includeMarkets ? 72106000 : null,
  };
}

async function flushUi(ticks = 8) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

async function mountAndFlush(element: React.ReactElement) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(element);
  });
  await flushUi();
  return {
    host,
    cleanup: () => {
      act(() => root.unmount());
      document.body.removeChild(host);
    },
  };
}

describe("#13426/#13963 finished golf tournament page wrappers preserve >24h blended charts", () => {
  beforeEach(() => {
    evolutionCalls.length = 0;
    mockFetchTournamentTimeline.mockReset();
    mockFetchFuturesHistory.mockReset();
    mockFetchGolfTournament.mockReset();
    mockFetchGolfLeaderboard.mockReset();
    mockFetchSportHierarchyDetail.mockReset();
    mockParams = { slug: "the-masters" };
    mockFetchGolfLeaderboard.mockResolvedValue({ has_snapshot: false, players: [] });
    mockFetchSportHierarchyDetail.mockResolvedValue({
      name: "Golf",
      leagues: [{ slug: "pga", name: "PGA Tour" }],
    });
  });

  it("GolfWinnerEvolutionChart keeps a 6-month-old blended chart when golfTournamentSettled=true and falls back at 25h when unfinished", async () => {
    mockFetchTournamentTimeline.mockResolvedValueOnce(oldSettledBlendedPayload("the-masters", SIX_MONTHS_MS));
    const settled = await mountAndFlush(
      <GolfWinnerEvolutionViewWithFallback
        marketIds={[72106000]}
        marketNames={["The Masters Winner"]}
        marketName="The Masters — Win Probability"
        defaultTopN={8}
        hours={168}
        golfTournamentSlug="the-masters"
        golfTournamentSettled={true}
      />,
    );
    try {
      const rendered = settled.host.querySelector('[data-testid="mock-evolution-view"]');
      expect(rendered).not.toBeNull();
      expect(rendered?.getAttribute("data-slug")).toBe("the-masters");
      expect(rendered?.getAttribute("data-settled")).toBe("true");
      expect(mockFetchFuturesHistory).not.toHaveBeenCalled();
    } finally {
      settled.cleanup();
    }

    evolutionCalls.length = 0;
    mockFetchTournamentTimeline.mockResolvedValueOnce(
      oldSettledBlendedPayload("hero-world-challenge", 25 * HOUR),
    );
    mockFetchFuturesHistory.mockResolvedValueOnce({
      outcomes: [
        {
          outcome_id: 1,
          name: "Ben James",
          history: [
            { timestamp: new Date(Date.now() - 4 * HOUR).toISOString(), probability: 0.04 },
            { timestamp: new Date(Date.now() - 2 * HOUR).toISOString(), probability: 0.045 },
          ],
        },
      ],
    });

    const unfinished = await mountAndFlush(
      <GolfWinnerEvolutionViewWithFallback
        marketIds={[72106099]}
        marketNames={["Hero World Challenge Winner"]}
        marketName="Hero World Challenge — Win Probability"
        defaultTopN={8}
        hours={168}
        golfTournamentSlug="hero-world-challenge"
        golfTournamentSettled={false}
      />,
    );
    try {
      expect(mockFetchFuturesHistory).toHaveBeenCalledWith(72106099, 168, undefined, 30);
      const fallbackView = unfinished.host.querySelector('[data-testid="mock-evolution-view"]');
      expect(fallbackView).not.toBeNull();
      expect(fallbackView?.getAttribute("data-slug")).toBe("");
      expect(fallbackView?.getAttribute("data-market")).toBe("72106099");
    } finally {
      unfinished.cleanup();
    }
  });

  it("categories/golf/tournaments/[slug]/page passes golfTournamentSettled and draws a 6-month-old finished blended chart (wrapper fallback path)", async () => {
    mockParams = { slug: "the-masters" };
    mockFetchGolfTournament.mockResolvedValueOnce(completedTournamentDetail({ includeMarkets: false }));
    mockFetchTournamentTimeline.mockResolvedValueOnce(oldSettledBlendedPayload("the-masters", SIX_MONTHS_MS));

    const mounted = await mountAndFlush(<GolfTournamentPage />);
    try {
      const rendered = mounted.host.querySelector('[data-testid="mock-evolution-view"]');
      expect(rendered).not.toBeNull();
      expect(rendered?.getAttribute("data-slug")).toBe("the-masters");
      expect(rendered?.getAttribute("data-settled")).toBe("true");
      expect(mockFetchFuturesHistory).not.toHaveBeenCalled();
    } finally {
      mounted.cleanup();
    }
  });

  it("categories/golf/tournaments/[slug]/page passes golfTournamentSettled on the positionOptions EvolutionView path", async () => {
    mockParams = { slug: "the-masters" };
    mockFetchGolfTournament.mockResolvedValueOnce(completedTournamentDetail({ includeMarkets: true }));

    const mounted = await mountAndFlush(<GolfTournamentPage />);
    try {
      const rendered = mounted.host.querySelector('[data-testid="mock-evolution-view"]');
      expect(rendered).not.toBeNull();
      expect(rendered?.getAttribute("data-slug")).toBe("the-masters");
      expect(rendered?.getAttribute("data-settled")).toBe("true");
    } finally {
      mounted.cleanup();
    }
  });

  it("sport/[sport]/[league]/[slug]/page passes golfTournamentSettled and draws a 6-month-old finished blended chart", async () => {
    mockParams = { sport: "golf", league: "pga", slug: "the-masters" };
    mockFetchGolfTournament.mockResolvedValueOnce(completedTournamentDetail({ includeMarkets: true }));
    mockFetchTournamentTimeline.mockResolvedValueOnce(oldSettledBlendedPayload("the-masters", SIX_MONTHS_MS));

    const mounted = await mountAndFlush(<SportEventDetailPage />);
    try {
      const rendered = mounted.host.querySelector('[data-testid="mock-evolution-view"]');
      expect(rendered).not.toBeNull();
      expect(rendered?.getAttribute("data-slug")).toBe("the-masters");
      expect(rendered?.getAttribute("data-settled")).toBe("true");
      expect(mockFetchFuturesHistory).not.toHaveBeenCalled();
    } finally {
      mounted.cleanup();
    }
  });
});
