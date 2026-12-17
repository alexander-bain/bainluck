/**
 * Search (/search + CategoryBrowser) — failed vs truly empty states.
 *
 * - CategoryBrowser shows FailedReadNotice on rejected OR malformed 200 categories/browse replies
 *   instead of throwing TypeError or rendering "No markets found", and shows distinct empty copy
 *   only for empty arrays.
 * - SearchPage shows FailedReadNotice with retry when suggestions fail/malform, SearchErrorFallback
 *   when searchEvents fails or returns malformed 200 JSON, and SearchZeroState only on valid empty results.
 */
import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

let mockParams = new URLSearchParams();
jest.mock("next/navigation", () => ({
  __esModule: true,
  useSearchParams: () => mockParams,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: (props: React.ComponentProps<"a">) => <a {...props} />,
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesCategories: jest.fn(),
  fetchFuturesBrowse: jest.fn(),
  fetchSearchSuggestions: jest.fn(),
  searchEvents: jest.fn(),
}));
jest.mock("@/hooks", () => ({
  usePinnedEvents: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  useAnalytics: () => ({ track: jest.fn() }),
}));
jest.mock("@/hooks/useSearchPriceStream", () => ({
  useSearchPriceStream: (markets: unknown[], events: unknown[]) => ({
    patchMarket: (m: unknown) => m,
    patchEvent: (e: unknown) => e,
    _len: markets.length + events.length,
  }),
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: () => {} }));
jest.mock("@/components/LeagueChips", () => ({ __esModule: true, default: () => <div data-testid="league-chips" /> }));
jest.mock("@/components/EventCard", () => ({
  __esModule: true,
  default: ({ event }: { event?: { id?: number } }) => <div data-testid={`event-card-${event?.id ?? "unknown"}`} />,
}));
jest.mock("@/components/FuturesCard", () => ({
  __esModule: true,
  default: ({ games }: { games?: Array<{ id?: unknown } | null> }) => (
    <div
      data-testid="futures-card-proxy"
      data-has-null-game={String((games ?? []).some((g) => g === null))}
    />
  ),
}));
jest.mock("@/components/SearchFamilyCard", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/SearchTeamCard", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/discover/DiscoverCollectionCard", () => ({ __esModule: true, default: () => null }));

import SearchPage from "@/app/search/page";
import CategoryBrowser from "@/components/CategoryBrowser";
import {
  fetchFuturesCategories,
  fetchFuturesBrowse,
  fetchSearchSuggestions,
  searchEvents,
} from "@/lib/api";

interface FakeEl {
  nodeType?: number;
  tagName?: string;
  childNodes?: FakeEl[];
  textContent?: string;
  onclick?: () => void;
  [extra: string]: unknown;
}

function findAll(root: FakeEl | null | undefined, pred: (el: FakeEl) => boolean, out: FakeEl[] = []): FakeEl[] {
  if (!root) return out;
  if (root.nodeType === 1 && pred(root)) out.push(root);
  for (const ch of root.childNodes ?? []) findAll(ch, pred, out);
  return out;
}

const flush = async (rounds = 8) => {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
};

async function clickButton(btn: FakeEl | undefined) {
  await act(async () => {
    if (!btn) return;
    const propsKey = Object.keys(btn).find((k) => k.startsWith("__reactProps$"));
    const props = propsKey ? (btn[propsKey] as { onClick?: (e?: unknown) => void }) : undefined;
    if (typeof props?.onClick === "function") props.onClick({ preventDefault() {}, stopPropagation() {} });
    else if (typeof btn.onclick === "function") btn.onclick();
  });
  await flush();
}

describe("Search — failed vs truly empty states", () => {
  const mockCats = fetchFuturesCategories as jest.Mock;
  const mockBrowse = fetchFuturesBrowse as jest.Mock;
  const mockSuggest = fetchSearchSuggestions as jest.Mock;
  const mockSearch = searchEvents as jest.Mock;

  beforeEach(() => {
    mockParams = new URLSearchParams();
    (document.body as unknown as FakeEl).childNodes = [];
    jest.resetAllMocks();
  });

  it("CategoryBrowser: malformed 200 payload missing categories renders FailedReadNotice with retry, not crash or empty", async () => {
    mockCats
      .mockResolvedValueOnce({ ok: true })
      .mockResolvedValueOnce({ total: 0, categories: [] });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CategoryBrowser />
        </SWRConfig>,
      );
    });
    await flush();

    const h = host as unknown as FakeEl;
    expect(h.textContent).toContain("Couldn't load categories.");
    expect(h.textContent).not.toContain("No categories available");
    expect(findAll(h, (el) => el["role"] === "alert").length).toBeGreaterThanOrEqual(1);

    const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    expect(h.textContent).toContain("No categories available right now.");
    expect(findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);

    await act(async () => root.unmount());
  });

  it("CategoryMarkets: malformed browse response shows FailedReadNotice rather than 'No markets found'", async () => {
    mockCats.mockResolvedValue({ total: 1, categories: [{ key: "politics", count: 1 }] });
    mockBrowse.mockResolvedValueOnce({ ok: true });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CategoryBrowser />
        </SWRConfig>,
      );
    });
    await flush();

    const h = host as unknown as FakeEl;
    const polBtn = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Politics"))[0];
    await clickButton(polBtn);
    expect(h.textContent).toContain("Couldn't load these markets.");
    expect(h.textContent).not.toContain("No markets found");

    await act(async () => root.unmount());
  });

  it("SearchPage zero-state: failed suggestions shows retry notice instead of silent empty, and retries cleanly", async () => {
    mockCats.mockResolvedValue({ total: 1, categories: [{ key: "politics", count: 1 }] });
    mockSuggest
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ suggestions: [{ type: "query", query: "Mayor", label: "City race" }] });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <SearchPage />
        </SWRConfig>,
      );
    });
    await flush();

    const h = host as unknown as FakeEl;
    expect(h.textContent).toContain("Couldn't load suggestions.");
    const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    expect(h.textContent).not.toContain("Couldn't load suggestions.");
    expect(h.textContent).toContain("Mayor");

    await act(async () => root.unmount());
  });

  it("SearchPage query: malformed 200 search payload renders SearchErrorFallback instead of SearchZeroState, while true empty renders SearchZeroState", async () => {
    mockParams = new URLSearchParams("q=Harbor");
    mockSearch
      .mockResolvedValueOnce({ ok: true })
      .mockResolvedValueOnce({
        results: [],
        futures: [],
        teams: [],
        event_concepts: [],
        collections: [],
        pagination: { total_results: 0 },
      });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <SearchPage />
        </SWRConfig>,
      );
    });
    await flush();

    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "search-error-state").length).toBe(1);
    expect(h.textContent).not.toContain('No results for "Harbor"');

    const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    expect(findAll(h, (el) => el["data-testid"] === "search-error-state").length).toBe(0);
    expect(h.textContent).toContain('No results for "Harbor"');

    await act(async () => root.unmount());
  });

  it("CategoryBrowser: null reply shows retry error and category list without total omits count instead of crashing (#16097 Checker follow-up)", async () => {
    mockCats
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({ categories: [{ key: "politics", count: 4 }] });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CategoryBrowser />
        </SWRConfig>,
      );
    });
    await flush();

    const h = host as unknown as FakeEl;
    expect(h.textContent).toContain("Couldn't load categories.");
    expect(h.textContent).not.toContain("No categories available");

    const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    expect(h.textContent).toContain("Browse by category");
    expect(h.textContent).toContain("Politics");
    expect(h.textContent).not.toContain("Couldn't load categories.");

    await act(async () => root.unmount());
  });

  it("SearchPage: null entries in suggestions and search results do not crash the page (#16097 Checker follow-up)", async () => {
    mockCats.mockResolvedValue({ total: 1, categories: [{ key: "politics", count: 1 }] });
    mockSuggest.mockResolvedValueOnce({
      suggestions: [null, { type: "query", query: "Oakridge", label: "City race" }],
    });

    const host1 = document.createElement("div");
    const root1: Root = createRoot(host1);
    await act(async () => {
      root1.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <SearchPage />
        </SWRConfig>,
      );
    });
    await flush();
    expect((host1 as unknown as FakeEl).textContent).toContain("Oakridge");
    await act(async () => root1.unmount());

    mockParams = new URLSearchParams("q=Meadowlark");
    mockSearch.mockResolvedValueOnce({
      results: [null],
      futures: [null],
      teams: [null],
      event_concepts: [null],
      collections: [null],
      pagination: { total_results: 0 },
    });

    const host2 = document.createElement("div");
    const root2: Root = createRoot(host2);
    await act(async () => {
      root2.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <SearchPage />
        </SWRConfig>,
      );
    });
    await flush();
    expect((host2 as unknown as FakeEl).textContent).toContain('No results for "Meadowlark"');
    await act(async () => root2.unmount());
  });

  it("SearchPage: mixed null/valid results with missing pagination and futures do not crash or pass null games to FuturesCard (#16117 review)", async () => {
    mockParams = new URLSearchParams("q=Harbor");
    mockSearch.mockResolvedValueOnce({
      results: [
        null,
        {
          id: 101,
          home_team: "Harbor Hawks",
          away_team: "Bay Bears",
          commence_time: "2025-12-10T18:00:00Z",
          sport: "nba",
        },
      ],
      futures: [
        {
          id: 201,
          name: "Harbor title",
          sport_key: "nba",
          outcomes: [],
        },
      ],
      teams: [],
      event_concepts: [],
      collections: [],
      sports: [],
    });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <SearchPage />
        </SWRConfig>,
      );
    });
    await flush();

    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "search-section-event").length).toBe(1);
    expect(findAll(h, (el) => el["data-testid"] === "event-card-101").length).toBe(1);
    const futuresProxy = findAll(h, (el) => el["data-testid"] === "futures-card-proxy")[0];
    expect(futuresProxy).toBeDefined();
    expect(futuresProxy?.["data-has-null-game"]).toBe("false");
    expect(h.textContent).toContain("1 game");

    await act(async () => root.unmount());
  });
});
