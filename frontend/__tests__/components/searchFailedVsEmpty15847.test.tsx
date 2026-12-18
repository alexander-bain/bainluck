/**
 * Search (/search + CategoryBrowser) — failed vs truly empty states (#16117 v2).
 *
 * - CategoryBrowser omits missing total/per-category counts (never invents 0), drops invalid keys,
 *   separates HTTP 404/410 from retryable failures, and rejects null/malformed payloads with Retry.
 * - CategoryMarkets rejects null/malformed item arrays, handles 404/410 distinctly, and guards NaN Load More.
 * - SearchPage rejects [null] suggestions and [null] search result arrays with Retry rather than
 *   masquerading as empty, handles missing pagination/sports safely, and distinguishes 404/410 suggestions.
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
import CategoryBrowser, { fetchValidatedFuturesCategories } from "@/components/CategoryBrowser";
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

describe("Search — failed vs truly empty states (#16117 v2)", () => {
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

  it("CategoryBrowser: category missing key with total 1 shows FailedReadNotice with Retry, distinct from empty list", async () => {
    mockCats
      .mockResolvedValueOnce({ total: 1, categories: [{ count: 1 }] })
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
    const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    expect(retry).toBeDefined();

    await clickButton(retry);
    expect(h.textContent).toContain("No categories available right now.");

    await act(async () => root.unmount());
  });

  it("CategoryBrowser: failed refresh preserves already-loaded category buttons and recovers on Retry", async () => {
    const { useSWRConfig } = await import("swr");
    let scopedMutate: ((key: string) => Promise<unknown>) | null = null;
    function CaptureMutate() {
      const { mutate } = useSWRConfig();
      scopedMutate = (key: string) => mutate(key);
      return null;
    }
    mockCats
      .mockResolvedValueOnce({ total: 1, categories: [{ key: "politics", count: 1 }] })
      .mockRejectedValueOnce(Object.assign(new Error("Server error"), { status: 500 }))
      .mockResolvedValueOnce({ total: 1, categories: [{ key: "politics", count: 2 }] });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CaptureMutate />
          <CategoryBrowser />
        </SWRConfig>,
      );
    });
    await flush();

    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Politics"))).toHaveLength(1);

    // Trigger SWR revalidation that fails with 500 (SWR rejects/rethrows from mutate or sets error)
    await act(async () => {
      try {
        await scopedMutate?.("futures-categories");
      } catch {
        // Expected SWR revalidation error
      }
    });
    await flush();

    // Working button MUST remain on screen alongside Retry
    expect(findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Politics"))).toHaveLength(1);
    const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    expect(retry).toBeDefined();

    await clickButton(retry);
    expect(findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Politics"))).toHaveLength(1);
    expect(findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);

    await act(async () => root.unmount());
  });

  it("CategoryBrowser: missing per-category count omits count cleanly (never invents 0) while opening its list", async () => {
    mockCats.mockResolvedValue({
      total: 1,
      categories: [{ key: "politics" }],
    });
    mockBrowse.mockResolvedValueOnce({
      total: 1,
      items: [
        {
          id: 501,
          name: "Harbor Mayoral Race",
          category: "politics",
          top_outcomes: [{ id: 1, name: "Yes", probability: 55, movement: null }],
          outcome_count: 1,
        },
      ],
    });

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
    expect(polBtn).toBeDefined();
    expect(polBtn?.textContent).not.toContain("0");
    expect(String(polBtn?.["aria-label"] ?? "")).toBe("Browse Politics markets");

    await clickButton(polBtn);
    expect(h.textContent).toContain("Harbor Mayoral Race");

    await act(async () => root.unmount());
  });

  it("CategoryBrowser & CategoryMarkets: distinguish HTTP 404 and 410 without Retry", async () => {
    mockCats
      .mockRejectedValueOnce({ status: 404 })
      .mockRejectedValueOnce({ status: 410 })
      .mockResolvedValue({ total: 1, categories: [{ key: "politics", count: 1 }] });

    const host1 = document.createElement("div");
    const root1: Root = createRoot(host1);
    await act(async () => {
      root1.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CategoryBrowser />
        </SWRConfig>,
      );
    });
    await flush();
    const h1 = host1 as unknown as FakeEl;
    expect(findAll(h1, (el) => el["role"] === "status").length).toBeGreaterThanOrEqual(1);
    expect(h1.textContent).toContain("Category list not found");
    expect(findAll(h1, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    await act(async () => root1.unmount());

    const host2 = document.createElement("div");
    const root2: Root = createRoot(host2);
    await act(async () => {
      root2.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CategoryBrowser />
        </SWRConfig>,
      );
    });
    await flush();
    const h2 = host2 as unknown as FakeEl;
    expect(h2.textContent).toContain("This category list is no longer listed");
    expect(findAll(h2, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    await act(async () => root2.unmount());

    mockBrowse.mockRejectedValueOnce({ status: 404 });
    const host3 = document.createElement("div");
    const root3: Root = createRoot(host3);
    await act(async () => {
      root3.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CategoryBrowser />
        </SWRConfig>,
      );
    });
    await flush();
    const h3 = host3 as unknown as FakeEl;
    const polBtn = findAll(h3, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Politics"))[0];
    await clickButton(polBtn);
    expect(findAll(h3, (el) => el["role"] === "status").length).toBeGreaterThanOrEqual(1);
    expect(h3.textContent).toContain("Category not found");
    expect(findAll(h3, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    await act(async () => root3.unmount());
  });

  it("CategoryMarkets: malformed browse response or item missing name/outcomes shows FailedReadNotice rather than blank link or 'No markets found'", async () => {
    mockCats.mockResolvedValue({ total: 1, categories: [{ key: "politics", count: 1 }] });
    mockBrowse
      .mockResolvedValueOnce({ ok: true })
      .mockResolvedValueOnce({ total: 1, items: [{ id: 501 }] })
      .mockResolvedValueOnce({
        total: 1,
        items: [
          {
            id: 501,
            name: "Harbor Mayoral Race",
            category: "politics",
            top_outcomes: [{ id: 1, name: "Yes", probability: 55, movement: null }],
            outcome_count: 1,
          },
        ],
      });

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

    const retry1 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry1);
    expect(h.textContent).toContain("Couldn't load these markets.");
    expect(findAll(h, (el) => el.tagName === "A")).toHaveLength(0);

    const retry2 = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry2);
    expect(h.textContent).toContain("Harbor Mayoral Race");

    await act(async () => root.unmount());
  });

  it("fetchValidatedFuturesCategories rejects mixed category array (one valid + one missing key) so shared Search SWR cache keeps loaded list", async () => {
    mockCats.mockResolvedValueOnce({
      total: 2,
      categories: [{ key: "politics", count: 1 }, { count: 1 }],
    });
    await expect(fetchValidatedFuturesCategories()).rejects.toMatchObject({ status: 502 });
  });

  it("SearchPage zero-state: failed, null-item, 404, and 410 suggestions behave distinctly and recover on retry", async () => {
    mockCats.mockResolvedValue({ total: 1, categories: [{ key: "politics", count: 1 }] });
    mockSuggest
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce({ suggestions: [null] })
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
    let retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    // [null] suggestion list must still show Retry notice, never look like empty suggestions
    expect(h.textContent).toContain("Couldn't load suggestions.");
    retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    expect(h.textContent).not.toContain("Couldn't load suggestions.");
    expect(h.textContent).toContain("Mayor");
    await act(async () => root.unmount());

    mockSuggest.mockRejectedValueOnce({ status: 404 }).mockRejectedValueOnce({ status: 410 });
    const host404 = document.createElement("div");
    const root404: Root = createRoot(host404);
    await act(async () => {
      root404.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <SearchPage />
        </SWRConfig>,
      );
    });
    await flush();
    const h404 = host404 as unknown as FakeEl;
    expect(h404.textContent).toContain("Suggestion list not found");
    expect(findAll(h404, (el) => el["role"] === "status").length).toBeGreaterThanOrEqual(1);
    expect(findAll(h404, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    await act(async () => root404.unmount());

    const host410 = document.createElement("div");
    const root410: Root = createRoot(host410);
    await act(async () => {
      root410.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <SearchPage />
        </SWRConfig>,
      );
    });
    await flush();
    const h410 = host410 as unknown as FakeEl;
    expect(h410.textContent).toContain("This suggestion list is no longer listed");
    expect(findAll(h410, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
    await act(async () => root410.unmount());
  });

  it("SearchPage query: malformed 200 or [null] results render SearchErrorFallback with Retry instead of fake empty", async () => {
    mockParams = new URLSearchParams("q=Harbor");
    mockSearch
      .mockResolvedValueOnce({ ok: true })
      .mockResolvedValueOnce({
        results: [null],
        futures: [],
        teams: [],
        event_concepts: [],
        collections: [],
        pagination: { total_results: 0 },
      })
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

    let retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    expect(findAll(h, (el) => el["data-testid"] === "search-error-state").length).toBe(1);
    expect(h.textContent).not.toContain('No results for "Harbor"');

    retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))[0];
    await clickButton(retry);
    expect(findAll(h, (el) => el["data-testid"] === "search-error-state").length).toBe(0);
    expect(h.textContent).toContain('No results for "Harbor"');

    await act(async () => root.unmount());
  });

  it("SearchPage: partial payload omitting pagination and sports renders cleanly without crashing", async () => {
    mockParams = new URLSearchParams("q=Harbor");
    mockSearch.mockResolvedValueOnce({
      results: [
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
    expect(h.textContent).toContain("2 results · 1 game · 1 market");
    expect(h.textContent).not.toContain("Page ");

    await act(async () => root.unmount());
  });

  it("SearchPage suggestions: hides unrecognized detail codes behind safe 404/410 copy", async () => {
    mockParams = new URLSearchParams("");
    mockSuggest
      .mockRejectedValueOnce(Object.assign(new Error("ERR_SEARCH_UNAVAILABLE"), { status: 404 }))
      .mockRejectedValueOnce(Object.assign(new Error("ERR_SEARCH_UNAVAILABLE"), { status: 410 }));

    for (const [status, expectedMsg] of [
      [404, "This suggestion list does not exist, or it has been removed."],
      [410, "This suggestion list was removed from the site and is not coming back."],
    ] as const) {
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
      expect(h.textContent).toContain(expectedMsg);
      expect(h.textContent).not.toContain("ERR_SEARCH_UNAVAILABLE");
      expect(findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Try again"))).toHaveLength(0);
      await act(async () => root.unmount());
    }
  });
});
