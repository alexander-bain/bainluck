/**
 * @jest-environment jsdom
 */
/**
 * #14341 — /search holds its spacing and reserved slot height across loading transitions.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

let mockParams = new URLSearchParams();
jest.mock("next/navigation", () => ({
  useSearchParams: () => mockParams,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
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
  useSearchPriceStream: () => ({
    patchMarket: <T,>(m: T) => m,
    patchEvent: <T,>(e: T) => e,
  }),
}));
jest.mock("@/components/CategoryBrowser", () => ({
  __esModule: true,
  default: () => <div data-testid="mock-category-browser">Categories</div>,
}));
jest.mock("@/components/LeagueChips", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/EventCard", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/FuturesCard", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/SearchFamilyCard", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/SearchTeamCard", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/discover/DiscoverCollectionCard", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/LoadingState", () => ({
  __esModule: true,
  default: ({ message }: { message: string }) => <p>{message}</p>,
}));
jest.mock("@/components/ErrorState", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/SearchDegradedState", () => ({ __esModule: true, default: () => null }));
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));

const mockFetchSearchSuggestions = jest.fn();
const mockFetchFuturesCategories = jest.fn();
const mockSearchEvents = jest.fn();
jest.mock("@/lib/api", () => ({
  searchEvents: (...args: unknown[]) => mockSearchEvents(...args),
  fetchSearchSuggestions: (...args: unknown[]) => mockFetchSearchSuggestions(...args),
  fetchFuturesCategories: (...args: unknown[]) => mockFetchFuturesCategories(...args),
}));

import SearchPage from "@/app/search/page";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

describe("#14341 /search hold-still slots and spacing", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockParams = new URLSearchParams();
    mockFetchSearchSuggestions.mockReset();
    mockFetchFuturesCategories.mockReset();
    mockSearchEvents.mockReset();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    host.remove();
  });

  it("holds viewport height while zero-state loads and uses non-collapsing pt-6 padding on suggestions", async () => {
    const sug = deferred<{ suggestions: Array<{ query: string; label: string; type: string; event_id?: number }> }>();
    const cat = deferred<{ total: number; categories: Array<{ key: string; count: number }> }>();
    mockFetchSearchSuggestions.mockReturnValue(sug.promise);
    mockFetchFuturesCategories.mockReturnValue(cat.promise);

    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map() }}>
          <SearchPage />
        </SWRConfig>,
      );
    });

    const loadingSlot = host.querySelector('[data-testid="search-zero-loading"]') as HTMLElement | null;
    expect(loadingSlot).not.toBeNull();
    expect(loadingSlot?.className).toContain("min-h-[680px]");

    await act(async () => {
      sug.resolve({
        suggestions: [{ query: "harbor-league-one", label: "Starts soon", type: "event", event_id: 901 }],
      });
      cat.resolve({ total: 10, categories: [{ key: "sports", count: 10 }] });
      await Promise.resolve();
    });

    const loadedSlot = host.querySelector('[data-testid="search-zero-loaded"]') as HTMLElement | null;
    expect(loadedSlot).not.toBeNull();
    expect(loadedSlot?.className).toContain("min-h-[680px]");

    const sugEl = host.querySelector('[data-testid="search-suggestions"]') as HTMLElement | null;
    expect(sugEl).not.toBeNull();
    expect(sugEl?.className).toContain("pt-6");
    expect(sugEl?.className).not.toContain("mt-6");
  });

  it("reserves 680px height while search query results load", async () => {
    mockParams = new URLSearchParams("q=harbor");
    const pendingSearch = deferred<unknown>();
    mockSearchEvents.mockReturnValue(pendingSearch.promise);

    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map() }}>
          <SearchPage />
        </SWRConfig>,
      );
    });

    const resultsLoading = host.querySelector('[data-testid="search-results-loading"]') as HTMLElement | null;
    expect(resultsLoading).not.toBeNull();
    expect(resultsLoading?.className).toContain("min-h-[680px]");
  });
});
