/**
 * #13426 — Website golf tournament charts read the blended, field-normalized
 * `/api/golf/tournaments/{slug}/probability-timeline` route first and fall back
 * to one-market history only when the blended route errors or returns no points.
 */
import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const mockFetchTournamentTimeline = jest.fn();
const mockFetchFuturesHistory = jest.fn();
const mockFetchMultiMarketHistory = jest.fn();
const mockFetchFuturesMarket = jest.fn();

jest.mock("@/lib/api", () => {
  const actual = jest.requireActual("@/lib/api");
  return {
    ...actual,
    fetchGolfTournamentProbabilityTimeline: (...args: unknown[]) =>
      mockFetchTournamentTimeline(...args),
    fetchFuturesHistory: (...args: unknown[]) => mockFetchFuturesHistory(...args),
    fetchMultiMarketHistory: (...args: unknown[]) => mockFetchMultiMarketHistory(...args),
    fetchFuturesMarket: (...args: unknown[]) => mockFetchFuturesMarket(...args),
  };
});

type SwrOptions = {
  refreshInterval?: number;
  shouldRetryOnError?: boolean;
  revalidateOnFocus?: boolean;
  revalidateOnReconnect?: boolean;
  onError?: (err: unknown) => void;
};
type SwrEntry = {
  key: unknown;
  fetcher: (() => Promise<unknown>) | null;
  options: SwrOptions | undefined;
  data: unknown;
  error: unknown;
  isLoading: boolean;
};
let swrState: SwrEntry = {
  key: null,
  fetcher: null,
  options: undefined,
  data: undefined,
  error: undefined,
  isLoading: false,
};

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown, fetcher: (() => Promise<unknown>) | null, options?: SwrOptions) => {
    if (key !== null && fetcher) {
      swrState = { ...swrState, key, fetcher, options };
    }
    return {
      data: swrState.data,
      error: swrState.error,
      isLoading: swrState.isLoading,
      mutate: () => undefined,
    };
  },
}));

import {
  fetchGolfTournamentHistoryWithFallback,
  filterOutcomeHistoryByHours,
  hasDrawableTimelineOutcomes,
  isTimelineFreshEnough,
  normalizeGolferNameKey,
  timelineResponseToFuturesHistory,
  timelineResponseToOutcomeHistory,
  UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
} from "@/lib/golfTournamentTimeline";
import SettledPathChart from "@/components/event/SettledPathChart";
import RaceToTitleChart, { raceTopSelection } from "@/components/event/RaceToTitleChart";
import { EvolutionView } from "@/components/EvolutionView";
import type { EventConceptCompetitor, ProbabilityTimelineResponse } from "@/lib/types";

const NOW = Date.now();
const HOUR = 3_600_000;

function sampleBlendedPayload(
  slug = "hero-world-challenge",
  latestOffsetHours = 2,
): ProbabilityTimelineResponse {
  const firstOffsetHours = Math.max(latestOffsetHours + 24, 72);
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
        timestamp: new Date(NOW - firstOffsetHours * HOUR).toISOString(),
        outcomes: {
          "Ben James": 0.039,
          "Doug Ghim": 0.035,
          "Brian Harman": 0.033,
          Field: 0.893,
        },
      },
      {
        timestamp: new Date(NOW - latestOffsetHours * HOUR).toISOString(),
        outcomes: {
          "Ben James": 0.042,
          "Doug Ghim": 0.038,
          "Brian Harman": 0.032,
          Field: 0.888,
        },
      },
    ],
    outcomes: [
      { id: 1, name: "Ben James", current_probability: 0.042, rank: 1 },
      { id: 2, name: "Doug Ghim", current_probability: 0.038, rank: 2 },
      { id: 3, name: "Brian Harman", current_probability: 0.032, rank: 3 },
      { id: null, name: "Field", current_probability: 0.888 },
    ],
  };
}

describe("#13426 golfTournamentTimeline helpers", () => {
  beforeEach(() => {
    mockFetchTournamentTimeline.mockReset();
    mockFetchFuturesHistory.mockReset();
    mockFetchMultiMarketHistory.mockReset();
    mockFetchFuturesMarket.mockReset();
    swrState = { key: null, fetcher: null, options: undefined, data: undefined, error: undefined, isLoading: false };
  });

  it("drops synthetic Field, maps competitor outcome_id by normalized name, and rejects empty timelines", () => {
    const res = sampleBlendedPayload();
    const competitors: EventConceptCompetitor[] = [
      { name: "Ben James", probability: 0.042, outcome_id: 901 },
      { name: "Doug Ghim", probability: 0.038 }, // missing outcome_id
    ];

    const outcomes = timelineResponseToOutcomeHistory(res, competitors);
    expect(outcomes.map((o) => o.name)).toEqual(["Ben James", "Doug Ghim", "Brian Harman"]);
    expect(outcomes[0].outcome_id).toBe(901);
    expect(outcomes[0].history).toHaveLength(2);
    expect(outcomes[0].history[1].probability).toBe(0.042);
    expect(hasDrawableTimelineOutcomes(outcomes)).toBe(true);

    const converted = timelineResponseToFuturesHistory(res, competitors);
    expect(converted?.blended_tournament_timeline).toBe(true);
    expect(converted?.outcomes).toHaveLength(3);

    const empty = { ...res, timeline: [] };
    expect(timelineResponseToFuturesHistory(empty)).toBeNull();

    const singleTimestamp = { ...res, timeline: [res.timeline[0]] };
    expect(timelineResponseToFuturesHistory(singleTimestamp)).toBeNull();
  });

  it("normalizes accented/punctuated golfer names cleanly", () => {
    expect(normalizeGolferNameKey("Ludvig Åberg")).toBe("ludvig aberg");
    expect(normalizeGolferNameKey("J.J. Spaun")).toBe("j j spaun");
  });

  it("filters blended points by hour cutoff without changing non-zero/all range", () => {
    const outcomes = timelineResponseToOutcomeHistory(sampleBlendedPayload());
    const only24h = filterOutcomeHistoryByHours(outcomes, 36, NOW);
    expect(only24h[0].history).toHaveLength(1);
    const allRange = filterOutcomeHistoryByHours(outcomes, 0, NOW);
    expect(allRange[0].history).toHaveLength(2);
  });

  it("uses blended tournament timeline when present and skips fallback", async () => {
    const blended = sampleBlendedPayload("the-rsm-classic");
    mockFetchTournamentTimeline.mockResolvedValueOnce(blended);
    const fallback = jest.fn();

    const out = await fetchGolfTournamentHistoryWithFallback({
      slug: "the-rsm-classic",
      fallback,
    });

    expect(mockFetchTournamentTimeline).toHaveBeenCalledWith("the-rsm-classic", {
      top: 20,
      hours: 168,
      range: "full",
    });
    expect(fallback).not.toHaveBeenCalled();
    expect(out.blended_tournament_timeline).toBe(true);
    expect(out.outcomes[0].name).toBe("Ben James");
  });

  it("falls back cleanly when the blended route errors or returns empty points", async () => {
    const legacy = {
      market_id: 70709343,
      market_name: "Fallback Market",
      hours: 168,
      outcomes: [
        {
          outcome_id: 11,
          name: "Legacy Golfer",
          history: [
            { timestamp: new Date(NOW - 4 * HOUR).toISOString(), probability: 0.15, american_odds: null, bookmaker: "kalshi" },
            { timestamp: new Date(NOW - 2 * HOUR).toISOString(), probability: 0.18, american_odds: null, bookmaker: "kalshi" },
          ],
        },
      ],
    };

    mockFetchTournamentTimeline.mockRejectedValueOnce(new Error("timeout"));
    const fb1 = jest.fn().mockResolvedValueOnce(legacy);
    const r1 = await fetchGolfTournamentHistoryWithFallback({ slug: "the-rsm-classic", fallback: fb1 });
    expect(fb1).toHaveBeenCalledTimes(1);
    expect(r1.outcomes[0].name).toBe("Legacy Golfer");

    mockFetchTournamentTimeline.mockResolvedValueOnce({ ...sampleBlendedPayload(), timeline: [] });
    const fb2 = jest.fn().mockResolvedValueOnce(legacy);
    const r2 = await fetchGolfTournamentHistoryWithFallback({ slug: "the-rsm-classic", fallback: fb2 });
    expect(fb2).toHaveBeenCalledTimes(1);
    expect(r2.outcomes[0].name).toBe("Legacy Golfer");
  });

  it("pins the exact 24-hour boundary edge for unfinished freshness (ms-1 fresh, ms stale, ms+1 stale)", () => {
    const underEdge = sampleBlendedPayload("hero-world-challenge", 0);
    underEdge.timeline[1].timestamp = new Date(
      NOW - (UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS - 1000),
    ).toISOString();
    expect(
      isTimelineFreshEnough(
        timelineResponseToOutcomeHistory(underEdge),
        UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
        NOW,
      ),
    ).toBe(true);

    const exactEdge = sampleBlendedPayload("hero-world-challenge", 0);
    exactEdge.timeline[1].timestamp = new Date(
      NOW - UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
    ).toISOString();
    expect(
      isTimelineFreshEnough(
        timelineResponseToOutcomeHistory(exactEdge),
        UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
        NOW,
      ),
    ).toBe(false);

    const pastEdge = sampleBlendedPayload("hero-world-challenge", 0);
    pastEdge.timeline[1].timestamp = new Date(
      NOW - (UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS + 1000),
    ).toISOString();
    expect(
      isTimelineFreshEnough(
        timelineResponseToOutcomeHistory(pastEdge),
        UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
        NOW,
      ),
    ).toBe(false);
  });

  it("rejects >=24h stale timelines for unfinished tournaments while keeping settled timelines and calling onBlendedError", async () => {
    const stalePayload = sampleBlendedPayload("hero-world-challenge", 25);
    const staleOutcomes = timelineResponseToOutcomeHistory(stalePayload);
    expect(isTimelineFreshEnough(staleOutcomes, UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS, NOW)).toBe(false);
    expect(isTimelineFreshEnough(staleOutcomes, undefined, NOW)).toBe(true);
    expect(
      timelineResponseToFuturesHistory(stalePayload, undefined, {
        maxAgeMs: UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
        nowMs: NOW,
      }),
    ).toBeNull();
    expect(timelineResponseToFuturesHistory(stalePayload)).not.toBeNull();

    const fallbackData = {
      market_id: 72106000,
      market_name: "Fallback",
      hours: 168,
      outcomes: [],
    };
    mockFetchTournamentTimeline.mockResolvedValueOnce(stalePayload);
    const fbStale = jest.fn().mockResolvedValueOnce(fallbackData);
    const onBlendedError = jest.fn();
    const staleRes = await fetchGolfTournamentHistoryWithFallback({
      slug: "hero-world-challenge",
      maxAgeMs: UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
      nowMs: NOW,
      onBlendedError,
      fallback: fbStale,
    });
    expect(fbStale).toHaveBeenCalledTimes(1);
    expect(onBlendedError).not.toHaveBeenCalled();
    expect(staleRes.market_id).toBe(72106000);

    mockFetchTournamentTimeline.mockRejectedValueOnce(new Error("20s timeout"));
    const fbErr = jest.fn().mockResolvedValueOnce(fallbackData);
    await fetchGolfTournamentHistoryWithFallback({
      slug: "the-masters",
      maxAgeMs: UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS,
      nowMs: NOW,
      onBlendedError,
      fallback: fbErr,
    });
    expect(fbErr).toHaveBeenCalledTimes(1);
    expect(onBlendedError).toHaveBeenCalledTimes(1);
  });
});

describe("#13426 SettledPathChart & RaceToTitleChart & EvolutionView wiring", () => {
  beforeEach(() => {
    mockFetchTournamentTimeline.mockReset();
    mockFetchFuturesHistory.mockReset();
    mockFetchMultiMarketHistory.mockReset();
    mockFetchFuturesMarket.mockReset();
    swrState = { key: null, fetcher: null, options: undefined, data: undefined, error: undefined, isLoading: false };
  });

  it("SettledPathChart reads blended route first (even >24h old) and disables retries/focus revalidation", async () => {
    const blended = sampleBlendedPayload("the-rsm-classic", 72);
    mockFetchTournamentTimeline.mockResolvedValueOnce(blended);

    renderToStaticMarkup(
      <SettledPathChart marketId={70709343} domain="golf" golfSlug="the-rsm-classic" championName="Ben James" />,
    );
    expect(swrState.key).toEqual(["event-settled-path-golf", "the-rsm-classic", 70709343, "Ben James"]);
    expect(swrState.options?.shouldRetryOnError).toBe(false);
    expect(swrState.options?.revalidateOnFocus).toBe(false);
    expect(swrState.options?.revalidateOnReconnect).toBe(false);
    const res = await swrState.fetcher!();
    expect(mockFetchTournamentTimeline).toHaveBeenCalledTimes(1);
    expect(mockFetchFuturesHistory).not.toHaveBeenCalled();
    expect((res as { blended_tournament_timeline?: boolean }).blended_tournament_timeline).toBe(true);

    // Fallback on error
    mockFetchTournamentTimeline.mockRejectedValueOnce(new Error("503"));
    mockFetchFuturesHistory.mockResolvedValueOnce({ market_id: 70709343, market_name: "Fallback", hours: 8760, outcomes: [] });
    await swrState.fetcher!();
    expect(mockFetchFuturesHistory).toHaveBeenCalledTimes(1);
  });

  it("RaceToTitleChart renders fresh blended lines, disables retries, and stops 60s refresh after error", async () => {
    const blended = sampleBlendedPayload("ryder-cup", 1);
    blended.outcomes.push({ id: 4, name: "Unpriced Golfer", current_probability: 0, rank: 4 });
    blended.timeline[0].outcomes["Unpriced Golfer"] = 0.05;
    blended.timeline[1].outcomes["Unpriced Golfer"] = 0.049;

    const competitors: EventConceptCompetitor[] = [
      { name: "Ben James", probability: 0.042 }, // outcome_id omitted like /api/event/event:golf:ryder-cup
      { name: "Doug Ghim", probability: 0.038 },
      { name: "Brian Harman", probability: 0.032 },
      { name: "Unpriced Golfer", probability: 0 },
    ];

    swrState = { key: null, fetcher: null, options: undefined, data: blended, error: undefined, isLoading: false };
    const html = renderToStaticMarkup(
      <RaceToTitleChart
        competitors={competitors}
        domain="golf"
        golfSlug="ryder-cup"
        hideWhenEmpty
      />,
    );

    expect(swrState.key).toEqual(["golf-tournament-timeline", "ryder-cup"]);
    expect(swrState.options?.refreshInterval).toBe(60_000);
    expect(swrState.options?.shouldRetryOnError).toBe(false);
    expect(swrState.options?.revalidateOnFocus).toBe(false);
    expect(swrState.options?.revalidateOnReconnect).toBe(false);
    expect(html).toContain("Race to the title");
    expect(html).toContain("Ben James");
    expect(html).toContain("Doug Ghim");
    expect(html).not.toContain("Unpriced Golfer");

    // Verify fetcher parameters share iOS cache key
    mockFetchTournamentTimeline.mockResolvedValueOnce(blended);
    await swrState.fetcher!();
    expect(mockFetchTournamentTimeline).toHaveBeenCalledWith("ryder-cup", {
      top: 20,
      hours: 168,
      range: "full",
    });

    // Verify raceTopSelection directly preserves #9391
    const outcomes = timelineResponseToOutcomeHistory(blended, competitors);
    const selected = raceTopSelection(competitors, outcomes, 5);
    expect(selected.has(1)).toBe(true);
    expect(selected.has(4)).toBe(false);
  });

  it("RaceToTitleChart hides unfinished >=24h stale Hero timeline, falls back on error, and stops 60s refresh when error is set", () => {
    const emptyCompetitors: EventConceptCompetitor[] = [
      { name: "Ben James", probability: 0.042, history: [] },
      { name: "Doug Ghim", probability: 0.038, history: [] },
    ];
    swrState = {
      key: null,
      fetcher: null,
      options: undefined,
      data: sampleBlendedPayload("hero-world-challenge", 72),
      error: undefined,
      isLoading: false,
    };
    const staleHtml = renderToStaticMarkup(
      <RaceToTitleChart competitors={emptyCompetitors} domain="golf" golfSlug="hero-world-challenge" hideWhenEmpty />,
    );
    expect(staleHtml).toBe("");

    const competitorsWithHist: EventConceptCompetitor[] = [
      {
        name: "Team Europe",
        probability: 0.53,
        outcome_id: 10,
        history: [
          { timestamp: new Date(NOW - 3 * HOUR).toISOString(), probability: 0.52 },
          { timestamp: new Date(NOW - 1 * HOUR).toISOString(), probability: 0.53 },
        ],
      },
      {
        name: "Team USA",
        probability: 0.39,
        outcome_id: 20,
        history: [
          { timestamp: new Date(NOW - 3 * HOUR).toISOString(), probability: 0.4 },
          { timestamp: new Date(NOW - 1 * HOUR).toISOString(), probability: 0.39 },
        ],
      },
    ];

    swrState = { key: null, fetcher: null, options: undefined, data: undefined, error: new Error("timeout"), isLoading: false };
    const setStates: unknown[] = [];
    const origUseState = React.useState;
    const useStateSpy = jest.spyOn(React, "useState").mockImplementation(((init?: unknown) => {
      const val = typeof init === "function" ? (init as () => unknown)() : init;
      return [val, (next: unknown) => setStates.push(next)];
    }) as typeof React.useState);
    let fallbackHtml = "";
    try {
      fallbackHtml = renderToStaticMarkup(
        <RaceToTitleChart competitors={competitorsWithHist} domain="golf" golfSlug="ryder-cup" hideWhenEmpty />,
      );
      expect(fallbackHtml).toContain("Team Europe");
      expect(fallbackHtml).toContain("Team USA");
      expect(swrState.options?.shouldRetryOnError).toBe(false);
      expect(typeof swrState.options?.onError).toBe("function");
      swrState.options?.onError?.(new Error("timeout"));
      expect(setStates).toContain("ryder-cup");

      // Once blendedFailedSlug holds "ryder-cup", refreshInterval drops to 0.
      let replacedFailedSlug = false;
      useStateSpy.mockImplementation(((init?: unknown) => {
        const val = typeof init === "function" ? (init as () => unknown)() : init;
        if (!replacedFailedSlug && val === null) {
          replacedFailedSlug = true;
          return ["ryder-cup", () => undefined];
        }
        return [val, () => undefined];
      }) as typeof React.useState);
      renderToStaticMarkup(
        <RaceToTitleChart competitors={competitorsWithHist} domain="golf" golfSlug="ryder-cup" hideWhenEmpty />,
      );
      expect(swrState.options?.refreshInterval).toBe(0);
    } finally {
      useStateSpy.mockRestore();
      expect(origUseState).toBeDefined();
    }

    swrState = {
      key: null,
      fetcher: null,
      options: undefined,
      data: { ...sampleBlendedPayload("presidents-cup"), timeline: [] },
      error: undefined,
      isLoading: false,
    };
    const emptyHtml = renderToStaticMarkup(
      <RaceToTitleChart competitors={emptyCompetitors} domain="golf" golfSlug="presidents-cup" hideWhenEmpty />,
    );
    expect(emptyHtml).toBe("");

    // With hideWhenEmpty, loading stays hidden before fallback or blended points resolve.
    swrState = {
      key: null,
      fetcher: null,
      options: undefined,
      data: undefined,
      error: undefined,
      isLoading: true,
    };
    const loadingHtml = renderToStaticMarkup(
      <RaceToTitleChart competitors={emptyCompetitors} domain="golf" golfSlug="hero-world-challenge" hideWhenEmpty />,
    );
    expect(loadingHtml).toBe("");
  });

  it("EvolutionView reads blended route on Win stage, enforces 24h guard unless settled, disables retries, and skips blended on Top 5", async () => {
    const freshBlended = sampleBlendedPayload("ryder-cup", 2);
    mockFetchTournamentTimeline.mockResolvedValueOnce(freshBlended);

    renderToStaticMarkup(
      <EvolutionView
        marketId={72106000}
        golfTournamentSlug="ryder-cup"
        positionOptions={[
          { key: "top_5", label: "Top 5", marketId: 72106001 },
          { key: "win", label: "Win", marketId: 72106000 },
        ]}
      />,
    );
    expect(String(swrState.key)).toContain("golf-tournament-evolution-ryder-cup");
    expect(swrState.options?.shouldRetryOnError).toBe(false);
    expect(swrState.options?.revalidateOnFocus).toBe(false);
    const winRes = await swrState.fetcher!();
    expect(mockFetchTournamentTimeline).toHaveBeenCalledTimes(1);
    expect((winRes as { blended_tournament_timeline?: boolean }).blended_tournament_timeline).toBe(true);

    // Unfinished Hero >=24h old falls back to marketId
    mockFetchTournamentTimeline.mockResolvedValueOnce(sampleBlendedPayload("hero-world-challenge", 72));
    mockFetchFuturesHistory.mockResolvedValueOnce({ market_id: 72106000, market_name: "Fallback", hours: 168, outcomes: [] });
    renderToStaticMarkup(
      <EvolutionView
        marketId={72106000}
        golfTournamentSlug="hero-world-challenge"
      />,
    );
    const heroFallback = await swrState.fetcher!();
    expect(mockFetchFuturesHistory).toHaveBeenCalledTimes(1);
    expect((heroFallback as { blended_tournament_timeline?: boolean }).blended_tournament_timeline).toBeUndefined();

    // Settled tournament preserves >24h blended timeline
    mockFetchTournamentTimeline.mockResolvedValueOnce(sampleBlendedPayload("the-rsm-classic", 72));
    renderToStaticMarkup(
      <EvolutionView
        marketId={72106000}
        golfTournamentSlug="the-rsm-classic"
        golfTournamentSettled
      />,
    );
    const settledRes = await swrState.fetcher!();
    expect((settledRes as { blended_tournament_timeline?: boolean }).blended_tournament_timeline).toBe(true);

    // Non-win stage ignores golfTournamentSlug
    mockFetchFuturesHistory.mockResolvedValueOnce({ market_id: 72106001, market_name: "Top 5", hours: 168, outcomes: [] });
    renderToStaticMarkup(
      <EvolutionView
        marketId={72106001}
        golfTournamentSlug="ryder-cup"
        positionOptions={[{ key: "top_5", label: "Top 5", marketId: 72106001 }]}
      />,
    );
    expect(String(swrState.key)).toBe("futures-evolution-72106001-week");
    await swrState.fetcher!();
    expect(mockFetchFuturesHistory).toHaveBeenCalledTimes(2);
  });

  it("golf tournament pages move <section> inside EvolutionViewWithFallback so empty fallback leaves no empty section", () => {
    const pages = [
      path.resolve(__dirname, "../../app/categories/golf/tournaments/[slug]/page.tsx"),
      path.resolve(__dirname, "../../app/sport/[sport]/[league]/[slug]/page.tsx"),
    ];
    for (const filePath of pages) {
      const src = fs.readFileSync(filePath, "utf8");
      expect(src).toContain("UNFINISHED_GOLF_TIMELINE_MAX_AGE_MS");
      expect(src).not.toMatch(/<section>\s*(?:<h2[^>]*>.*?<\/h2>\s*)?<EvolutionViewWithFallback/);
    }
  });
});
