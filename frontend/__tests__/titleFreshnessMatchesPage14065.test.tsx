/**
 * #14065: first-visit market and game titles/share images must read live, not stale-while-revalidate.
 *
 * Next.js `fetch(..., { next: { revalidate: 60 } })` serves the previous visit's
 * Data Cache entry first and refreshes in the background, leaving the browser
 * title, OG/Twitter tags, and unfurl image one visit behind on quiet pages.
 */
import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const mockImages: React.ReactElement[] = [];

jest.mock("next/og", () => ({
  __esModule: true,
  ImageResponse: function ImageResponse(element: React.ReactElement) {
    mockImages.push(element);
    return { __stub: "ImageResponse" };
  },
}));

import { generateMetadata as generateFuturesMetadata } from "@/app/futures/[id]/layout";
import FuturesOgImage from "@/app/futures/[id]/opengraph-image";
import { generateMetadata as generateEventMetadata } from "@/app/events/[id]/layout";
import EventsOgImage from "@/app/events/[id]/opengraph-image";
import { METADATA_FETCH_TIMEOUT_MS } from "@/lib/metadataFetch";

type FetchInitWithNext = RequestInit & {
  next?: { revalidate?: number | false };
};

interface MutableQuietClockFetch {
  fetchMock: jest.MockedFunction<typeof fetch>;
  setPayload: (urlSubstring: string, payload: unknown) => void;
  advanceQuietSpell: () => void;
}

function createQuietRevalidateSimulator(): MutableQuietClockFetch {
  const originPayloads = new Map<string, unknown>();
  const dataCache = new Map<string, { value: unknown; expired: boolean }>();

  const lookupOrigin = (url: string): unknown => {
    for (const [needle, payload] of Array.from(originPayloads.entries())) {
      if (url.includes(needle)) return payload;
    }
    return null;
  };

  const fetchMock = jest.fn(async (input: RequestInfo | URL, init?: FetchInitWithNext) => {
    const url = String(input);
    const livePayload = lookupOrigin(url);
    if (!livePayload) {
      return {
        ok: false,
        status: 404,
        json: async () => ({ detail: "Not found" }),
      } as Response;
    }

    const revalidate = init?.next?.revalidate;
    let served: unknown = livePayload;

    if (init?.cache !== "no-store" && typeof revalidate === "number") {
      const cached = dataCache.get(url);
      if (cached) {
        served = cached.value;
        if (cached.expired) {
          // Simulate Next.js SWR Data Cache: serve stale on this visit, refresh for next visit.
          dataCache.set(url, { value: structuredClone(livePayload), expired: false });
        }
      } else {
        dataCache.set(url, { value: structuredClone(livePayload), expired: false });
      }
    }

    return {
      ok: true,
      status: 200,
      json: async () => structuredClone(served),
    } as Response;
  }) as jest.MockedFunction<typeof fetch>;

  return {
    fetchMock,
    setPayload: (needle, payload) => {
      originPayloads.set(needle, payload);
    },
    advanceQuietSpell: () => {
      for (const entry of Array.from(dataCache.values())) {
        entry.expired = true;
      }
    },
  };
}

function makeQuietMarketPayload(georgiaProb: number) {
  return {
    id: 181,
    name: "2026 College Football National Championship",
    status: "open",
    representation: "verified_title",
    mutually_exclusive: true,
    lead_outcome_id: 973,
    outcomes: [
      { id: 973, name: "Georgia", probability: georgiaProb },
      { id: 988, name: "Notre Dame", probability: 0.185 },
      { id: 977, name: "Texas", probability: 0.125 },
    ],
  };
}

function makeQuietGamePayload(homeProb: number, awayProb: number) {
  return {
    id: 15176004,
    sport: "americanfootball_nfl",
    sport_key: "americanfootball_nfl",
    home_team: "Bengals",
    away_team: "Saints",
    home_score: null,
    away_score: null,
    status: "scheduled",
    commence_time: new Date(Date.now() + 3600 * 1000).toISOString(),
    hero_probability: homeProb,
    hero_probability_away: awayProb,
    hero_probability_source: "blend",
    current_odds: {
      home_probability: homeProb,
      away_probability: awayProb,
    },
  };
}

beforeEach(() => {
  mockImages.length = 0;
});

describe("#14065 all four metadata and OG routes bypass SWR Data Cache", () => {
  it("passes { cache: 'no-store' } and never next.revalidate across market, game, and tournament metadata/images", async () => {
    const calls: Array<{ url: string; init?: FetchInitWithNext }> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const typedInit = init as FetchInitWithNext | undefined;
      calls.push({ url, init: typedInit });
      if (url.includes("/api/futures/181")) {
        return { ok: true, status: 200, json: async () => makeQuietMarketPayload(0.385) } as Response;
      }
      if (url.includes("/api/events/15310688")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            id: 15310688,
            sport: "tennis_atp_us_open",
            sport_key: "tennis_atp_us_open",
            home_team: "Alexander Zverev",
            away_team: "Ben Shelton",
            home_score: null,
            away_score: null,
            status: "completed",
            commence_time: "2026-09-10T18:00:00Z",
            hero_probability: 1.0,
            hero_probability_away: 0.0,
            hero_probability_source: "settled",
            current_odds: { home_probability: 0.6, away_probability: 0.4 },
          }),
        } as Response;
      }
      if (url.includes("/api/tournaments/by-event/15310688")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            result: {
              winner_entity_key: "zverev",
              players: [
                { entity_key: "zverev", display_name: "Alexander Zverev", is_winner: true },
                { entity_key: "shelton", display_name: "Ben Shelton", is_winner: false },
              ],
            },
          }),
        } as Response;
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    }) as jest.MockedFunction<typeof fetch>;

    await generateFuturesMetadata({ params: Promise.resolve({ id: "181" }) });
    await FuturesOgImage({ params: { id: "181" } });
    await generateEventMetadata({ params: Promise.resolve({ id: "15310688" }) });
    await EventsOgImage({ params: { id: "15310688" } });

    expect(calls.length).toBe(5);
    for (const call of calls) {
      expect(call.init).toEqual(
        expect.objectContaining({
          cache: "no-store",
          signal: expect.any(AbortSignal),
        }),
      );
      expect(call.init?.next?.revalidate).toBeUndefined();
    }
  });
});

describe("#14065 first visit after a quiet spell shows the live probability, not the prior visit's", () => {
  it("updates quiet market 181 immediately when the leader moves from 28% to 39%", async () => {
    const sim = createQuietRevalidateSimulator();
    global.fetch = sim.fetchMock;

    sim.setPayload("/api/futures/181", makeQuietMarketPayload(0.28));
    const firstVisit = await generateFuturesMetadata({ params: Promise.resolve({ id: "181" }) });
    await FuturesOgImage({ params: { id: "181" } });
    expect(firstVisit.title).toContain("Georgia 28%");
    expect(renderToStaticMarkup(mockImages[0])).toContain("28%");

    // Quiet spell passes, origin moves to 39%.
    sim.advanceQuietSpell();
    sim.setPayload("/api/futures/181", makeQuietMarketPayload(0.385));

    mockImages.length = 0;
    const revisitAfterQuietSpell = await generateFuturesMetadata({ params: Promise.resolve({ id: "181" }) });
    await FuturesOgImage({ params: { id: "181" } });

    expect(revisitAfterQuietSpell.title).toContain("Georgia 39%");
    expect(revisitAfterQuietSpell.openGraph?.title).toContain("Georgia 39%");
    expect(revisitAfterQuietSpell.twitter?.title).toContain("Georgia 39%");
    expect(revisitAfterQuietSpell.description).toContain("Georgia 39%");
    expect(revisitAfterQuietSpell.title).not.toContain("28%");
    expect(renderToStaticMarkup(mockImages[0])).toContain("39%");
    expect(renderToStaticMarkup(mockImages[0])).not.toContain("28%");
  });

  it("updates quiet game 15176004 immediately when the matchup moves from 40/60 to 55/45", async () => {
    const sim = createQuietRevalidateSimulator();
    global.fetch = sim.fetchMock;

    sim.setPayload("/api/events/15176004", makeQuietGamePayload(0.6, 0.4));
    const firstVisit = await generateEventMetadata({ params: Promise.resolve({ id: "15176004" }) });
    await EventsOgImage({ params: { id: "15176004" } });
    expect(String(firstVisit.title)).toContain("Saints 40%, Bengals 60%");
    expect(renderToStaticMarkup(mockImages[0])).toContain("40%");
    expect(renderToStaticMarkup(mockImages[0])).toContain("60%");

    // Quiet spell passes, origin moves to Saints 55% / Bengals 45%.
    sim.advanceQuietSpell();
    sim.setPayload("/api/events/15176004", makeQuietGamePayload(0.45, 0.55));

    mockImages.length = 0;
    const revisitAfterQuietSpell = await generateEventMetadata({ params: Promise.resolve({ id: "15176004" }) });
    await EventsOgImage({ params: { id: "15176004" } });

    expect(String(revisitAfterQuietSpell.title)).toContain("Saints 55%, Bengals 45%");
    expect(String(revisitAfterQuietSpell.openGraph?.title)).toContain("Saints 55%, Bengals 45%");
    expect(String(revisitAfterQuietSpell.twitter?.title)).toContain("Saints 55%, Bengals 45%");
    expect(String(revisitAfterQuietSpell.description)).toContain("Saints a 55% win probability");
    expect(String(revisitAfterQuietSpell.description)).toContain("Bengals a 45% win probability");
    expect(String(revisitAfterQuietSpell.description)).not.toContain("40%");
    expect(String(revisitAfterQuietSpell.title)).not.toContain("40%");
    const html = renderToStaticMarkup(mockImages[0]);
    expect(html).toContain("55%");
    expect(html).toContain("45%");
    expect(html).not.toContain("40%");
  });
});

function createHangingAbortFetch(hangNeedle?: string): jest.MockedFunction<typeof fetch> {
  return jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (hangNeedle && !url.includes(hangNeedle)) {
      if (url.includes("/api/events/15310688")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            id: 15310688,
            sport: "tennis_atp_us_open",
            sport_key: "tennis_atp_us_open",
            home_team: "Alexander Zverev",
            away_team: "Ben Shelton",
            home_score: null,
            away_score: null,
            status: "completed",
            commence_time: "2026-09-10T18:00:00Z",
            hero_probability: 1.0,
            hero_probability_away: 0.0,
            hero_probability_source: "settled",
            current_odds: { home_probability: 0.6, away_probability: 0.4 },
          }),
        } as Response);
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) } as Response);
    }
    return new Promise<Response>((_resolve, reject) => {
      const signal = init?.signal;
      if (signal?.aborted) {
        reject(new DOMException("The operation was aborted.", "AbortError"));
        return;
      }
      signal?.addEventListener(
        "abort",
        () => reject(new DOMException("The operation was aborted.", "AbortError")),
        { once: true },
      );
    });
  }) as jest.MockedFunction<typeof fetch>;
}

describe("#14065 slow origin reads time out cleanly into the no-number fallback", () => {
  it("keeps metadata fetches within ~2 seconds and returns the no-number fallback on timeout", async () => {
    expect(METADATA_FETCH_TIMEOUT_MS).toBeGreaterThanOrEqual(1500);
    expect(METADATA_FETCH_TIMEOUT_MS).toBeLessThanOrEqual(2500);

    jest.useFakeTimers();
    try {
      global.fetch = createHangingAbortFetch();

      const marketMetaPromise = generateFuturesMetadata({ params: Promise.resolve({ id: "181" }) });
      await jest.advanceTimersByTimeAsync(METADATA_FETCH_TIMEOUT_MS + 10);
      const marketMeta = await marketMetaPromise;
      expect(marketMeta.title).toBe("Market Odds");
      expect(String(marketMeta.title)).not.toMatch(/\d+%/);
      expect(marketMeta.robots).toBeUndefined();

      mockImages.length = 0;
      const marketOgPromise = FuturesOgImage({ params: { id: "181" } });
      await jest.advanceTimersByTimeAsync(METADATA_FETCH_TIMEOUT_MS + 10);
      await marketOgPromise;
      expect(mockImages).toHaveLength(1);
      const marketOgHtml = renderToStaticMarkup(mockImages[0]);
      expect(marketOgHtml).toContain("Market Odds");
      expect(marketOgHtml).not.toContain("Georgia");

      const gameMetaPromise = generateEventMetadata({ params: Promise.resolve({ id: "15176004" }) });
      await jest.advanceTimersByTimeAsync(METADATA_FETCH_TIMEOUT_MS + 10);
      const gameMeta = await gameMetaPromise;
      expect(gameMeta.title).toBe("Game Odds");
      expect(String(gameMeta.title)).not.toMatch(/\d+%/);
      expect(gameMeta.robots).toBeUndefined();

      mockImages.length = 0;
      const gameOgPromise = EventsOgImage({ params: { id: "15176004" } });
      await jest.advanceTimersByTimeAsync(METADATA_FETCH_TIMEOUT_MS + 10);
      await gameOgPromise;
      expect(mockImages).toHaveLength(1);
      const gameOgHtml = renderToStaticMarkup(mockImages[0]);
      expect(gameOgHtml).toContain("Game Odds");
      expect(gameOgHtml).not.toContain("Bengals");

      // Tournament secondary read also respects the budget without blocking game metadata.
      global.fetch = createHangingAbortFetch("/api/tournaments/by-event/15310688");
      const tournamentGamePromise = generateEventMetadata({
        params: Promise.resolve({ id: "15310688" }),
      });
      await jest.advanceTimersByTimeAsync(METADATA_FETCH_TIMEOUT_MS + 10);
      const tournamentGameMeta = await tournamentGamePromise;
      expect(String(tournamentGameMeta.title)).toContain("Shelton");
      expect(String(tournamentGameMeta.title)).not.toBe("Game Odds");
    } finally {
      jest.useRealTimers();
    }
  });
});

describe("#14065 source guard keeps revalidate options out of market and game metadata/image routes", () => {
  const guardedFiles = [
    "app/futures/[id]/layout.tsx",
    "app/futures/[id]/opengraph-image.tsx",
    "app/events/[id]/layout.tsx",
    "app/events/[id]/opengraph-image.tsx",
  ];

  it.each(guardedFiles)("%s uses cache: 'no-store' and never sets revalidate", (relPath) => {
    const absPath = path.resolve(__dirname, "..", relPath);
    const source = fs.readFileSync(absPath, "utf8");
    expect(source).toContain('cache: "no-store"');
    expect(source).not.toMatch(/revalidate\s*:/);
    expect(source).not.toMatch(/export\s+const\s+revalidate\s*=/);
  });
});
