/** @jest-environment jsdom */
/**
 * #13013 / #14341 — Real-SWR keyboard focus retention across /sports regrouping
 * refreshes (Checker #16792#issuecomment-8111368647, Coordinator #issuecomment-8111441663).
 *
 * Uses the real SportsPage, real cards, real links, and real SWR with a fresh
 * cache and fake timers advancing 30 seconds across:
 *   1. Forward regrouping (1 NBA + 1 NHL -> 2 NBA + 1 NHL), focus on NBA or NHL
 *   2. Reverse regrouping (2 NBA + 1 NHL -> 1 NBA + 1 NHL), focus on NBA or NHL
 *   3. Unchanged and score-only polls retaining the exact same DOM node
 *   4. Reader moving focus elsewhere (focus not stolen)
 *   5. Reader explicitly blurring a link (focus not stolen)
 *   6. Focused game itself going final (focus not yanked to Finished)
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import type { FeedItem } from "@/lib/types";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const NOW = Date.parse("2026-12-27T01:30:00Z");
const HOUR = 60 * 60 * 1000;
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();

const mockFetchFeed = jest.fn();
const mockFetchGroupedFeed = jest.fn();
const mockFetchSportHierarchy = jest.fn();

jest.mock("next/link", () => ({
  __esModule: true,
  default: React.forwardRef<HTMLAnchorElement, React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }>(
    function MockLink({ href, children, ...rest }, ref) {
      return (
        <a ref={ref} href={href} {...rest}>
          {children}
        </a>
      );
    },
  ),
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  __esModule: true,
  fetchFeed: (...args: unknown[]) => mockFetchFeed(...args),
  fetchGroupedFeed: (...args: unknown[]) => mockFetchGroupedFeed(...args),
  fetchSportHierarchy: (...args: unknown[]) => mockFetchSportHierarchy(...args),
}));
jest.mock("@/hooks", () => ({
  __esModule: true,
  useAnalytics: () => ({ track: () => undefined }),
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));
jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useAuthContext: () => ({ user: null, isAuthenticated: false }),
  useOptionalAuthContext: () => null,
}));
jest.mock("@/hooks/useCategoryInterests", () => ({
  ...jest.requireActual("@/hooks/useCategoryInterests"),
  __esModule: true,
  useCategoryInterests: () => ({
    interests: {},
    setInterest: () => true,
    loadError: null,
    retryLoad: () => undefined,
  }),
}));
jest.mock("@/hooks/useDiscoverPriceStream", () => ({
  __esModule: true,
  useDiscoverPriceStream: (groups: unknown[]) => ({
    items: groups,
    setPriceVisibility: () => undefined,
  }),
}));
jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => undefined }),
}));
jest.mock("@/components/motion", () => {
  const react = jest.requireActual("react");
  const div = react.forwardRef(
    (
      { initial: _i, animate: _a, transition: _t, ...rest }: Record<string, unknown>,
      ref: unknown,
    ) => react.createElement("div", { ...rest, ref }),
  );
  div.displayName = "motion.div";
  return { __esModule: true, motion: { div } };
});
jest.mock("@/components/OnboardingBanner", () => ({ __esModule: true, default: () => null }));

import SportsPage from "@/app/sports/page";

function makeGame(
  id: number,
  sport: string,
  sportName: string,
  away: string,
  home: string,
  status: "live" | "completed" = "live",
  over: Record<string, unknown> = {},
): FeedItem {
  return {
    type: "event",
    score: 80 - id,
    data: {
      id,
      external_id: `fx-${id}`,
      sport,
      sport_name: sportName,
      away_team: away,
      home_team: home,
      commence_time: at(-1),
      ended_at: status === "completed" ? at(-0.1) : undefined,
      status,
      away_score: 82,
      home_score: 79,
      current_odds: { home_probability: 0.45, away_probability: 0.55 },
      prematch_odds: { home_probability: 0.5, away_probability: 0.5 },
      espn: status === "live" ? { period: "3rd", game_clock: "4:18" } : undefined,
      event_tags: ["tier:1"],
      ...over,
    },
  } as unknown as FeedItem;
}

const feedOf = (items: FeedItem[]) => ({
  items,
  total: items.length,
  limit: 20,
  offset: 0,
  has_more: false,
});

const NBA_1 = makeGame(1, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls");
const NHL_2 = makeGame(2, "icehockey_nhl", "NHL", "Lake Comets", "Red Foxes");
const NBA_3 = makeGame(3, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks");

describe("/sports keyboard focus retention across regrouping refreshes (#16792)", () => {
  let host: HTMLDivElement;
  let root: Root;
  let currentFeedItems: FeedItem[];

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date(NOW) });
    Object.defineProperty(globalThis, "IntersectionObserver", {
      configurable: true,
      value: class {
        observe() {}
        disconnect() {}
      },
    });
    window.history.replaceState(null, "", "/sports");
    currentFeedItems = [];
    mockFetchFeed.mockReset().mockImplementation(async (params?: { include_futures?: boolean }) => {
      if (params?.include_futures === false) return feedOf([]);
      return feedOf(currentFeedItems);
    });
    mockFetchGroupedFeed.mockReset().mockResolvedValue({
      feed: [],
      total: 0,
      limit: 20,
      offset: 0,
    });
    mockFetchSportHierarchy.mockReset().mockResolvedValue({ sports: [] });

    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    jest.useRealTimers();
    jest.restoreAllMocks();
  });

  async function flush() {
    for (let i = 0; i < 6; i++) {
      await act(async () => {
        await Promise.resolve();
      });
    }
  }

  async function mount(initialItems: FeedItem[]) {
    currentFeedItems = initialItems;
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
          <SportsPage />
        </SWRConfig>,
      );
    });
    await flush();
  }

  async function pollWith(nextItems: FeedItem[]) {
    currentFeedItems = nextItems;
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await flush();
  }

  const cardLink = (id: number) =>
    host.querySelector<HTMLAnchorElement>(`[data-testid="sports-card"] a[href="/events/${id}"]`);

  test.each([1, 2])(
    "forward regrouping (1 NBA + 1 NHL -> 2 NBA + 1 NHL) preserves focus on /events/%i",
    async (focusedId) => {
      await mount([NBA_1, NHL_2]);
      const initialLink = cardLink(focusedId)!;
      expect(initialLink).not.toBeNull();
      await act(async () => initialLink.focus());
      expect(document.activeElement).toBe(initialLink);

      await pollWith([NBA_1, NHL_2, NBA_3]);

      const active = document.activeElement as HTMLAnchorElement | null;
      expect(active).not.toBeNull();
      expect(active?.isConnected).toBe(true);
      expect(active?.getAttribute("href")).toBe(`/events/${focusedId}`);
    },
  );

  test.each([1, 2])(
    "reverse regrouping (2 NBA + 1 NHL -> 1 NBA + 1 NHL when NBA #3 goes final) preserves focus on /events/%i",
    async (focusedId) => {
      await mount([NBA_1, NBA_3, NHL_2]);
      const initialLink = cardLink(focusedId)!;
      expect(initialLink).not.toBeNull();
      await act(async () => initialLink.focus());
      expect(document.activeElement).toBe(initialLink);

      const nba3Final = makeGame(3, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "completed");
      await pollWith([NBA_1, NHL_2, nba3Final]);

      const active = document.activeElement as HTMLAnchorElement | null;
      expect(active).not.toBeNull();
      expect(active?.isConnected).toBe(true);
      expect(active?.getAttribute("href")).toBe(`/events/${focusedId}`);
    },
  );

  test("unchanged and score-only polls keep the exact same focused DOM node", async () => {
    await mount([NBA_1, NHL_2]);
    const initialLink = cardLink(1)!;
    await act(async () => initialLink.focus());

    await pollWith([NBA_1, NHL_2]);
    expect(document.activeElement).toBe(initialLink);

    const nba1Updated = makeGame(1, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls", "live", {
      away_score: 85,
      home_score: 81,
    });
    await pollWith([nba1Updated, NHL_2]);
    expect(document.activeElement).toBe(initialLink);
  });

  test("does not steal focus when the reader moved focus elsewhere before regrouping", async () => {
    await mount([NBA_1, NHL_2]);
    const initialLink = cardLink(2)!;
    await act(async () => initialLink.focus());

    const dayPill = [...host.querySelectorAll<HTMLButtonElement>('[data-testid="sports-day-row"] button')][0];
    await act(async () => dayPill.focus());
    expect(document.activeElement).toBe(dayPill);

    await pollWith([NBA_1, NHL_2, NBA_3]);
    expect(document.activeElement).toBe(dayPill);
  });

  test("does not steal focus when the reader explicitly blurred the link before regrouping", async () => {
    await mount([NBA_1, NHL_2]);
    const initialLink = cardLink(2)!;
    await act(async () => {
      initialLink.focus();
      initialLink.blur();
    });
    expect(document.activeElement).toBe(document.body);

    await pollWith([NBA_1, NHL_2, NBA_3]);
    expect(document.activeElement).toBe(document.body);
  });

  test("does not yank focus into Finished when the focused live game itself goes final", async () => {
    await mount([NBA_1, NBA_3, NHL_2]);
    const nba3Link = cardLink(3)!;
    await act(async () => nba3Link.focus());
    expect(document.activeElement).toBe(nba3Link);

    const nba3Final = makeGame(3, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "completed");
    await pollWith([NBA_1, NHL_2, nba3Final]);

    const finishedLink = host.querySelector('[data-section-key="results"] a[href="/events/3"]');
    expect(finishedLink).not.toBeNull();
    expect(document.activeElement).not.toBe(finishedLink);
  });

  test("holds visible live order, exact DOM node, and focus across forward + reverse polls (Checker #8123811838)", async () => {
    const liveHrefs = () =>
      [...host.querySelectorAll('[data-section-key="live"] [data-testid="sports-card"] a[href]')].map(
        (a) => a.getAttribute("href"),
      );

    await mount([NBA_1, NHL_2]);
    const nhlLink = cardLink(2)!;
    await act(async () => nhlLink.focus());
    expect(liveHrefs()).toEqual(["/events/1", "/events/2"]);
    expect(document.activeElement).toBe(nhlLink);

    // Next poll adds a second live NBA game (#3): must append, never jump ahead of focused NHL #2
    await pollWith([NBA_1, NHL_2, NBA_3]);
    expect(liveHrefs()).toEqual(["/events/1", "/events/2", "/events/3"]);
    expect(nhlLink.isConnected).toBe(true);
    expect(document.activeElement).toBe(nhlLink);
    expect(host.querySelector('[data-section-key="live"]')?.querySelectorAll("h3")).toHaveLength(0);

    // Following poll moves NBA #3 to final: NHL #2 remains second, same DOM node, still focused
    const nba3Final = makeGame(3, "basketball_nba", "NBA", "Stone Bears", "Cedar Hawks", "completed");
    await pollWith([NBA_1, NHL_2, nba3Final]);
    expect(liveHrefs()).toEqual(["/events/1", "/events/2"]);
    expect(nhlLink.isConnected).toBe(true);
    expect(document.activeElement).toBe(nhlLink);
  });

  test("keeps existing grouped league blocks stationary when a new live game arrives on poll", async () => {
    const liveHrefs = () =>
      [...host.querySelectorAll('[data-section-key="live"] [data-testid="sports-card"] a[href]')].map(
        (a) => a.getAttribute("href"),
      );
    const nba4 = makeGame(4, "basketball_nba", "NBA", "Mesa Suns", "Creek Foxes");

    await mount([NBA_1, NBA_3, NHL_2]);
    const nhlLink = cardLink(2)!;
    await act(async () => nhlLink.focus());
    expect(liveHrefs()).toEqual(["/events/1", "/events/3", "/events/2"]);

    // New NBA game appends at the end instead of inflating the NBA block above NHL #2
    await pollWith([NBA_1, NBA_3, NHL_2, nba4]);
    expect(liveHrefs()).toEqual(["/events/1", "/events/3", "/events/2", "/events/4"]);
    expect(nhlLink.isConnected).toBe(true);
    expect(document.activeElement).toBe(nhlLink);
  });
});
