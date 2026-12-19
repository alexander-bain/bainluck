/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockParams = new URLSearchParams();
const mockPush = jest.fn();
jest.mock("next/navigation", () => ({
  useSearchParams: () => mockParams,
  useRouter: () => ({ push: mockPush, replace: jest.fn() }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: undefined, error: undefined, isLoading: false }),
}));
jest.mock("@/hooks", () => ({
  usePinnedEvents: () => ({ isPinned: () => false, togglePin: jest.fn(), isMaxReached: false }),
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: jest.fn(), isMaxReached: false }),
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
  useAnalytics: () => ({ track: jest.fn() }),
}));
jest.mock("@/hooks/useSearchPriceStream", () => ({
  useSearchPriceStream: () => ({ patchMarket: <T,>(m: T) => m, patchEvent: <T,>(e: T) => e }),
}));
jest.mock("@/components/CategoryBrowser", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/LeagueChips", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/EventCard", () => ({
  __esModule: true,
  default: ({ event }: { event: { id: number } }) => <p>GAME {event.id}</p>,
}));
jest.mock("@/components/FuturesCard", () => ({
  __esModule: true,
  default: ({ market }: { market: { id: number; name: string } }) => (
    <div data-testid={`mock-futures-card-${market.id}`}>{market.name}</div>
  ),
}));
jest.mock("@/components/LoadingState", () => ({
  __esModule: true,
  default: ({ message }: { message: string }) => <p>{message}</p>,
}));
jest.mock("@/components/ErrorState", () => ({
  __esModule: true,
  default: ({ message }: { message: string }) => <p>{message}</p>,
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));

const mockSearchEvents = jest.fn();
const mockFetchSearchSuggestions = jest.fn();
jest.mock("@/lib/api", () => ({
  searchEvents: (...args: unknown[]) => mockSearchEvents(...args),
  fetchSearchSuggestions: (...args: unknown[]) => mockFetchSearchSuggestions(...args),
  fetchFuturesCategories: jest.fn(async () => ({ categories: [] })),
}));

import SearchPage from "@/app/search/page";
import {
  buildAroundChanceQuery,
  describeNumberSearchRule,
  formatNumberSearchCardBadge,
} from "@/lib/searchNumberShortcuts";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15578 — Search number shortcuts, rules, card reasons, and refresh", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    mockParams = new URLSearchParams();
    mockPush.mockReset();
    mockSearchEvents.mockReset();
    mockFetchSearchSuggestions.mockReset();
    mockFetchSearchSuggestions.mockResolvedValue({ suggestions: [] });
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it("renders all four shortcuts with rule explanations on the /search zero state and lets around-a-chance pick a target percent", async () => {
    await act(async () => {
      root?.render(<SearchPage />);
    });
    await flushUi();

    const shortcuts = host.querySelector('[data-testid="number-search-shortcuts"]');
    expect(shortcuts).not.toBeNull();
    expect(host.querySelector('[data-testid="number-shortcut-close_races"]')?.getAttribute("href")).toBe(
      "/search?q=close%20races",
    );
    expect(host.querySelector('[data-testid="number-shortcut-big_leads"]')?.getAttribute("href")).toBe(
      "/search?q=big%20leads",
    );
    expect(host.querySelector('[data-testid="number-shortcut-long_shots"]')?.getAttribute("href")).toBe(
      "/search?q=long%20shots",
    );
    expect(host.querySelector('[data-testid="number-shortcut-around-link"]')?.getAttribute("href")).toBe(
      "/search?q=around%2040%25",
    );
    expect(shortcuts?.textContent).toContain("Top two within 5 pts");
    expect(shortcuts?.textContent).toContain("37% to 43%");
    expect(shortcuts?.textContent).toContain("Top two 30+ pts apart");
    expect(shortcuts?.textContent).toContain("Yes/no at 10% or under");

    const preset75 = host.querySelector('[data-testid="number-shortcut-preset-75"]') as HTMLButtonElement;
    await act(async () => {
      preset75.click();
    });
    expect(host.querySelector('[data-testid="number-shortcut-around-link"]')?.getAttribute("href")).toBe(
      "/search?q=around%2075%25",
    );
    const aroundGo = host.querySelector('[data-testid="number-shortcut-around-go"]') as HTMLButtonElement;
    await act(async () => {
      aroundGo.click();
    });
    expect(mockPush).toHaveBeenCalledWith("/search?q=around%2075%25");
  });

  it("explains the active rule, renders gap/chance badges on the existing cards, and re-runs on refreshed numbers", async () => {
    mockParams = new URLSearchParams("q=close+races");
    mockSearchEvents
      .mockResolvedValueOnce({
        query: "close races",
        results: [],
        teams: [],
        futures: [
          {
            id: 501,
            name: "Maple League Winner",
            description: null,
            sport: null,
            sport_name: null,
            category: "Sports",
            llm_sport_category: "Sports",
            status: "open",
            source: "kalshi",
            external_id: null,
            outcomes: [],
            number_search: { kind: "close_races", gap_pct: 2, chance_pct: null, pool_limit: 400 },
          },
        ],
        futures_families: [],
        number_search: { kind: "close_races", target_pct: null, category: null, pool_limit: 400 },
        pagination: { page: 1, per_page: 25, total_results: 1, total_pages: 1, has_next: false, has_prev: false },
        sports: [],
      })
      .mockResolvedValueOnce({
        query: "close races",
        results: [],
        teams: [],
        futures: [
          {
            id: 501,
            name: "Maple League Winner",
            description: null,
            sport: null,
            sport_name: null,
            category: "Sports",
            llm_sport_category: "Sports",
            status: "open",
            source: "kalshi",
            external_id: null,
            outcomes: [],
            number_search: { kind: "close_races", gap_pct: 4, chance_pct: null, pool_limit: 400 },
          },
        ],
        futures_families: [],
        number_search: { kind: "close_races", target_pct: null, category: null, pool_limit: 400 },
        pagination: { page: 1, per_page: 25, total_results: 1, total_pages: 1, has_next: false, has_prev: false },
        sports: [],
      });

    await act(async () => {
      root?.render(<SearchPage />);
    });
    await flushUi();

    const banner = host.querySelector('[data-testid="number-search-banner"]');
    expect(banner?.textContent).toContain("Close races");
    expect(banner?.textContent).toContain("Top two outcomes within 5 points, closest first.");
    expect(host.querySelector('[data-testid="number-search-card-badge-501"]')?.textContent).toBe("Gap: 2 pts");
    expect(host.querySelector('[data-testid="mock-futures-card-501"]')?.textContent).toBe("Maple League Winner");

    const refreshBtn = host.querySelector('[data-testid="number-search-refresh"]') as HTMLButtonElement;
    await act(async () => {
      refreshBtn.click();
    });
    await flushUi();

    expect(mockSearchEvents).toHaveBeenCalledTimes(2);
    expect(mockSearchEvents.mock.calls[1][1]).toEqual(
      expect.objectContaining({ cache: "no-store" }),
    );
    expect(host.querySelector('[data-testid="number-search-card-badge-501"]')?.textContent).toBe("Gap: 4 pts");
  });

  it("formats rule summaries and card badges consistently for all four number search kinds", () => {
    expect(buildAroundChanceQuery(40)).toBe("around 40%");
    expect(describeNumberSearchRule({ kind: "around_chance", target_pct: 40, category: "politics" })).toEqual({
      title: "Around 40% in politics",
      rule: "37% to 43%, nearest to 40% first.",
    });
    expect(describeNumberSearchRule({ kind: "big_leads", category: null })).toEqual({
      title: "Big leads",
      rule: "Top two outcomes at least 30 points apart, largest gap first.",
    });
    expect(describeNumberSearchRule({ kind: "long_shots", category: "economics" })).toEqual({
      title: "Long shots in economics",
      rule: "Open yes or no markets at 10% or under, smallest first.",
    });
    expect(
      formatNumberSearchCardBadge({ number_search: { kind: "big_leads", gap_pct: 36, chance_pct: null } }),
    ).toBe("Gap: 36 pts");
    expect(
      formatNumberSearchCardBadge({ number_search: { kind: "long_shots", gap_pct: null, chance_pct: 7 } }),
    ).toBe("Chance: 7%");
  });

  it("renders number-search empty copy under the rule instead of the general no-results screen", async () => {
    mockParams = new URLSearchParams("q=close+races");
    mockSearchEvents.mockResolvedValueOnce({
      query: "close races",
      results: [],
      teams: [],
      futures: [],
      futures_families: [],
      number_search: { kind: "close_races", target_pct: null, category: null, pool_limit: 400 },
      pagination: { page: 1, per_page: 25, total_results: 0, total_pages: 0, has_next: false, has_prev: false },
      sports: [],
    });

    await act(async () => {
      root?.render(<SearchPage />);
    });
    await flushUi();

    expect(host.querySelector('a[href="/search"]')?.parentElement?.textContent).toBe("← Back to search");
    const banner = host.querySelector('[data-testid="number-search-banner"]');
    expect(banner?.textContent).toContain("Close races");
    expect(banner?.querySelector("h1")?.textContent).toBe("Close races");
    expect(host.querySelectorAll("h1")).toHaveLength(1);
    const matchesInBanner = (banner?.textContent?.match(/Close races/g) ?? []).length;
    expect(matchesInBanner).toBe(1);
    expect(host.querySelector('[data-testid="number-search-empty"]')?.textContent).toContain(
      "Nothing fits right now. The numbers move, so try again later.",
    );
    expect(host.textContent).not.toContain('No results for "close races"');
    expect(host.textContent).not.toContain("Try searching for");
    expect(host.querySelector('[data-testid="number-search-shortcuts"]')).not.toBeNull();
  });
});
