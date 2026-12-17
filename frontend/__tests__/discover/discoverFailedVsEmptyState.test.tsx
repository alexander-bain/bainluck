/**
 * Discover — Failed vs truly empty states on the real DiscoverPage.
 *
 * Guarantees:
 * - A failed request (network error, HTTP 500/429, or malformed HTTP 200 payload)
 *   renders FeedUnavailableNotice with role="alert" and a retry control, NEVER EndOfFeedCard.
 * - A failed retry/revalidation after an empty response renders FeedUnavailableNotice,
 *   never a blank screen.
 * - A true empty response (`{ items: [], has_more: false }`) renders EndOfFeedCard
 *   with role="status" and visually distinct copy/markup.
 * - A retry that succeeds clears the failure notice cleanly (never latched).
 */
import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

let mockOptionOn = true;
jest.mock("@/lib/launchSurfaces", () => ({
  get CHALLENGE_SURFACES_ENABLED() {
    return false;
  },
}));
jest.mock("@/lib/discover/openingEditionOption", () => ({
  get DISCOVER_OPENING_EDITION_ENABLED() {
    return mockOptionOn;
  },
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: (props: React.ComponentProps<"a">) => <a {...props} />,
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFeed: jest.fn(),
  fetchResolutions: jest.fn(),
}));
jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => ({
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: false,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
    getToken: jest.fn(),
  }),
}));
jest.mock("@/hooks/usePinnedCollection", () => ({
  usePinnedCollection: () => null,
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/hooks/useDiscoverPriceStream", () => ({
  useDiscoverPriceStream: (groups: unknown[]) => ({ items: groups, setPriceVisibility: () => {} }),
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: () => {} }));
jest.mock("@/lib/discoverInteractions", () => ({
  ...jest.requireActual("@/lib/discoverInteractions"),
  getDiscoverItemAnalytics: (item: { data: { id?: number } }) => ({
    content_type: "event",
    item_id: String(item?.data?.id),
    category: "politics",
    item_name: "card",
    score: 0,
    market_type: "unshaped",
  }),
  recordDiscoverInteraction: () => {},
  sendDiscoverInteraction: () => {},
}));
jest.mock("@/lib/discover/feedFreshness", () => ({ isStale: () => false }));
jest.mock("@/components/discover/utils", () => ({
  ...jest.requireActual("@/components/discover/utils"),
  feedItemHasRenderableContent: (item: { data?: { hide?: boolean } }) => !item?.data?.hide,
  collectSuppressedEnvelopes: () => [],
}));
jest.mock("@/components/DiscoverCard", () => {
  const card = ({ groupedItem }: { groupedItem: { item: { data: { id: number } } } }) => (
    <div data-testid="discover-card">{`card-${groupedItem.item.data.id}`}</div>
  );
  return {
    __esModule: true,
    default: card,
    GuessCard: jest.requireActual("@/components/discover/GuessCard").GuessCard,
    DailyChallengeCard: () => null,
    ResolutionCard: () => null,
    ResolutionGroup: () => null,
  };
});
jest.mock("@/components/discover/DiscoverCollectionCard", () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock("@/components/discover/MasonryCell", () => ({
  __esModule: true,
  MASONRY_GRID_CLASS: "grid",
  default: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
jest.mock("@/components/discover/FeedBootScript", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/discover/FirstRunOrientation", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/discover/SignInToPersonalizeInvite", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/discover/DiscoverSkeletonGrid", () => ({
  __esModule: true,
  default: () => <div data-testid="discover-skeleton" />,
}));

import DiscoverPage from "@/app/discover/page";
import { fetchFeed } from "@/lib/api";

class MemoryStorage {
  private m = new Map<string, string>();
  getItem(k: string) { return this.m.has(k) ? this.m.get(k)! : null; }
  setItem(k: string, v: string) { this.m.set(k, String(v)); }
  removeItem(k: string) { this.m.delete(k); }
  clear() { this.m.clear(); }
  key(i: number) { return [...this.m.keys()][i] ?? null; }
  get length() { return this.m.size; }
}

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
  for (const ch of root.childNodes ?? []) {
    findAll(ch, pred, out);
  }
  return out;
}

function findByTestId(root: FakeEl, id: string): FakeEl | null {
  return findAll(root, (el) => el["data-testid"] === id)[0] ?? null;
}

function textOf(root: FakeEl | null | undefined): string {
  if (!root) return "";
  return root.textContent ?? "";
}

const flush = async (rounds = 8) => {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
};

function setupGlobals() {
  const g = globalThis as unknown as Record<string, unknown>;
  const localStorage = new MemoryStorage();
  const sessionStorage = new MemoryStorage();
  const win = window as unknown as Record<string, unknown>;
  Object.assign(win, {
    localStorage,
    sessionStorage,
    scrollY: 0,
    innerHeight: 664,
    scrollTo: () => {},
    setTimeout,
    clearTimeout,
  });
  Object.assign(g, {
    localStorage,
    sessionStorage,
    requestAnimationFrame: (cb: () => void) => setTimeout(cb, 0) as unknown as number,
    cancelAnimationFrame: (id: number) => clearTimeout(id),
    IntersectionObserver: class {
      observe() {}
      disconnect() {}
      unobserve() {}
      takeRecords() { return []; }
    },
  });
  (document as unknown as Record<string, unknown>).visibilityState = "visible";
}

async function mountDiscover() {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root: Root = createRoot(host);
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <DiscoverPage />
      </SWRConfig>,
    );
  });
  await flush();
  return { host: host as unknown as FakeEl, root };
}

async function clickButton(btn: FakeEl | undefined) {
  await act(async () => {
    if (!btn) return;
    const propsKey = Object.keys(btn).find((k) => k.startsWith("__reactProps$"));
    const props = propsKey ? (btn[propsKey] as { onClick?: (e?: unknown) => void }) : undefined;
    if (typeof props?.onClick === "function") {
      props.onClick({ preventDefault() {}, stopPropagation() {} });
    } else if (typeof btn.onclick === "function") {
      btn.onclick();
    }
  });
  await flush();
}

describe("Discover — failed vs truly empty states", () => {
  const mockFetchFeed = fetchFeed as jest.Mock;

  beforeEach(() => {
    mockOptionOn = true;
    setupGlobals();
    (document.body as unknown as FakeEl).childNodes = [];
    mockFetchFeed.mockReset();
  });

  test("failed initial fetch renders failure notice with Try again and recovers on retry", async () => {
    const err = Object.assign(new Error("HTTP 500"), { status: 500 });
    mockFetchFeed.mockRejectedValueOnce(err);

    const { host, root } = await mountDiscover();

    const errorNode = findByTestId(host, "discover-feed-error");
    expect(errorNode).not.toBeNull();
    expect(errorNode?.role).toBe("alert");
    expect(textOf(errorNode)).toContain("We couldn't load the feed");
    expect(findByTestId(host, "discover-empty-state")).toBeNull();

    const retryBtn = findAll(errorNode, (el) => el.tagName === "BUTTON")[0];
    expect(textOf(retryBtn).trim()).toBe("Try again");

    mockFetchFeed.mockResolvedValueOnce({
      items: [{ type: "futures", score: 90, data: { id: 101, name: "Harbor winner" } }],
      total: 1,
      limit: 20,
      offset: 0,
      has_more: false,
      offset_mode: "offset",
    });

    await clickButton(retryBtn);

    expect(findByTestId(host, "discover-feed-error")).toBeNull();
    expect(findAll(host, (el) => el["data-testid"] === "discover-card")).toHaveLength(1);

    await act(async () => root.unmount());
  });

  test("true empty response renders distinct caught-up card, and failing Refresh feed shows error notice instead of blanking or faking empty", async () => {
    mockFetchFeed.mockResolvedValueOnce({
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
      offset_mode: "offset",
    });

    const { host, root } = await mountDiscover();

    const emptyNode = findByTestId(host, "discover-empty-state");
    expect(emptyNode).not.toBeNull();
    expect(emptyNode?.role).toBe("status");
    expect(emptyNode?.["data-empty-state-name"]).toBe("no-markets");
    expect(textOf(emptyNode)).toContain("You're all caught up");
    expect(findByTestId(host, "discover-feed-error")).toBeNull();

    const refreshBtn = findAll(emptyNode, (el) => el.tagName === "BUTTON").find(
      (b) => textOf(b).includes("Refresh feed"),
    );
    expect(refreshBtn).toBeDefined();

    mockFetchFeed.mockRejectedValueOnce(Object.assign(new Error("HTTP 503"), { status: 503 }));
    await clickButton(refreshBtn);

    const afterFailError = findByTestId(host, "discover-feed-error");
    expect(afterFailError).not.toBeNull();
    expect(afterFailError?.["data-reason"]).toBe("error");
    expect(textOf(afterFailError)).toContain("We couldn't load the feed");
    expect(textOf(afterFailError)).toContain("Try again");
    expect(findByTestId(host, "discover-empty-state")).toBeNull();

    const retryBtn = findAll(afterFailError, (el) => el.tagName === "BUTTON")[0];
    mockFetchFeed.mockResolvedValueOnce({
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
      offset_mode: "offset",
    });
    await clickButton(retryBtn);

    expect(findByTestId(host, "discover-feed-error")).toBeNull();
    expect(findByTestId(host, "discover-empty-state")).not.toBeNull();

    await act(async () => root.unmount());
  });

  test("malformed HTTP 200 payload missing items renders retryable failure, never EndOfFeedCard", async () => {
    mockOptionOn = false;
    mockFetchFeed.mockResolvedValueOnce({ ok: true });

    const { host, root } = await mountDiscover();

    expect(findByTestId(host, "discover-empty-state")).toBeNull();
    const errNode = findByTestId(host, "discover-feed-error");
    expect(errNode).not.toBeNull();
    expect(textOf(errNode)).toContain("We couldn't load the feed");
    expect(textOf(findAll(errNode, (el) => el.tagName === "BUTTON")[0]).trim()).toBe("Try again");

    await act(async () => root.unmount());
  });

  test("a feed list containing a null item renders retryable error instead of crashing or showing caught-up (#16096 Checker follow-up)", async () => {
    for (const optionOn of [true, false]) {
      mockOptionOn = optionOn;
      mockFetchFeed
        .mockResolvedValueOnce({
          items: [null],
          total: 1,
          limit: 20,
          offset: 0,
          has_more: false,
          offset_mode: "offset",
        })
        .mockResolvedValueOnce({
          items: [],
          total: 0,
          limit: 20,
          offset: 0,
          has_more: false,
          offset_mode: "offset",
        });

      const { host, root } = await mountDiscover();

      expect(findByTestId(host, "discover-empty-state")).toBeNull();
      const errNode = findByTestId(host, "discover-feed-error");
      expect(errNode).not.toBeNull();
      expect(errNode?.role).toBe("alert");
      const retryBtn = findAll(errNode, (el) => el.tagName === "BUTTON")[0];
      expect(textOf(retryBtn).trim()).toBe("Try again");

      await clickButton(retryBtn);
      expect(findByTestId(host, "discover-feed-error")).toBeNull();
      expect(findByTestId(host, "discover-empty-state")).not.toBeNull();

      await act(async () => root.unmount());
    }
  });

  test.each([
    [404, "not_found", "We couldn't find this feed"],
    [410, "removed", "This feed is no longer listed"],
  ])("HTTP %i distinguishes %s without Retry and offers Browse Sports", async (status, expectedReason, expectedHeadline) => {
    mockOptionOn = false;
    mockFetchFeed.mockRejectedValueOnce(Object.assign(new Error(`Missing (${status})`), { status }));

    const { host, root } = await mountDiscover();

    const errNode = findByTestId(host, "discover-feed-error");
    expect(errNode).not.toBeNull();
    expect(errNode?.role).toBe("status");
    expect(errNode?.["data-reason"]).toBe(expectedReason);
    expect(textOf(errNode)).toContain(expectedHeadline);
    expect(textOf(errNode)).not.toContain("We couldn't load the feed");
    expect(findAll(errNode, (el) => el.tagName === "BUTTON")).toHaveLength(0);
    const nextLink = findAll(errNode, (el) => el.tagName === "A")[0];
    expect(nextLink?.href).toBe("/sports");
    expect(textOf(nextLink)).toContain("Browse Sports");

    await act(async () => root.unmount());
  });
});
