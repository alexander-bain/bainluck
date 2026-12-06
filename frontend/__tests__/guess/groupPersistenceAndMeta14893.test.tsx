import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  parentNode?: { removeChild?: (node: DomNode) => void } | null;
  value?: string;
  href?: string;
  placeholder?: string;
  [extra: string]: unknown;
};

type MinimalDocument = {
  createElement: (tag: string) => DomNode & { focus?: () => void };
  body: { appendChild: (node: DomNode) => void };
};

const minimalDoc = minimalDom.document as unknown as MinimalDocument;
const rawCreateElement = minimalDoc.createElement;
minimalDoc.createElement = (tag: string) => {
  const el = rawCreateElement(tag);
  if (!el.focus) el.focus = () => {};
  return el;
};

const store = new Map<string, string>();
const localStorageShim = {
  getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
  setItem: (k: string, v: string) => {
    store.set(k, String(v));
  },
  removeItem: (k: string) => {
    store.delete(k);
  },
  clear: () => {
    store.clear();
  },
  key: (i: number) => Array.from(store.keys())[i] ?? null,
  get length() {
    return store.size;
  },
};

const listeners = new Map<string, Set<(ev: unknown) => void>>();
const locationObj = {
  origin: "https://bainluck.com",
  href: "https://bainluck.com/guess",
  pathname: "/guess",
  search: "",
  hash: "",
};
const replaceStateSpy = jest.fn((_state: unknown, _title: string, url?: string | URL | null) => {
  if (typeof url === "string") {
    const parsed = new URL(url, "https://bainluck.com");
    locationObj.pathname = parsed.pathname;
    locationObj.search = parsed.search;
    locationObj.hash = parsed.hash;
    locationObj.href = parsed.toString();
  }
});

const win = (globalThis as unknown as { window: Record<string, unknown> }).window ?? {};
Object.assign(win, {
  localStorage: localStorageShim,
  location: locationObj,
  history: { replaceState: replaceStateSpy, pushState: jest.fn() },
  scrollTo: jest.fn(),
  addEventListener: jest.fn((type: string, cb: (ev: unknown) => void) => {
    const set = listeners.get(type) ?? new Set();
    set.add(cb);
    listeners.set(type, set);
  }),
  removeEventListener: jest.fn((type: string, cb: (ev: unknown) => void) => {
    listeners.get(type)?.delete(cb);
  }),
  dispatchEvent: jest.fn((ev: { type?: string }) => {
    for (const cb of listeners.get(ev.type ?? "") ?? []) {
      cb(ev);
    }
    return true;
  }),
  navigator: { clipboard: { writeText: jest.fn(async () => {}) } },
});
(globalThis as unknown as { window: Record<string, unknown>; localStorage: unknown; navigator: unknown }).window = win;
(globalThis as unknown as { localStorage: unknown }).localStorage = localStorageShim;
Object.defineProperty(globalThis, "navigator", {
  value: { clipboard: { writeText: jest.fn(async () => {}) } },
  configurable: true,
});

const mockAuthState: {
  user: { uid: string; email: string | null; displayName: string | null; photoURL: string | null } | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
} = {
  user: null,
  isLoading: false,
  isAuthenticated: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
  getToken: jest.fn(),
};

let mockPathname = "/";
jest.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children?: React.ReactNode; [k: string]: unknown }) =>
    React.createElement("a", { href, ...rest }, children),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/components/Analytics/AnalyticsProvider", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/winChance", () => ({
  winChances: (_pack: unknown, entries: unknown[]) =>
    entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
  winChanceHistory: (_pack: unknown, entries: unknown[], upTo: number) =>
    Array.from({ length: upTo + 1 }, () =>
      entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
    ),
}));

import ChanceGame, { firstNameForGuessInput } from "@/app/guess/ChanceGame";
import GuessPageClient from "@/app/guess/GuessPageClient";
import { generateMetadata } from "@/app/guess/page";
import BottomNav from "@/components/BottomNav";
import DesktopNav from "@/components/DesktopNav";
import { _resetFunnelQueueForTest } from "@/lib/funnelCount";
import { cleanDailyNickname } from "@/lib/guess/api";
import { GUESS_PACK } from "@/lib/guess/pack";
import { buildGuessShareMetadata, buildGuessSharePageUrl } from "@/lib/guess/sharePreview";
import {
  clearPendingGroup,
  loadPendingGroup,
  loadTodayPendingPlayHref,
  saveBetCheckAnswer,
  saveLastPlayerName,
  savePendingGroup,
} from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2026-12-05", code: "p148" };

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function findByTestId(container: DomNode, testId: string): DomNode | undefined {
  return walk(container).find((node) => node["data-testid"] === testId);
}

function getReactProps(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? (node[key] as Record<string, unknown>) : {};
}

function setInputValue(node: DomNode, value: string): void {
  const onChange = getReactProps(node).onChange as ((e: { target: { value: string } }) => unknown) | undefined;
  if (!onChange) throw new Error("Missing onChange handler");
  node.value = value;
  onChange({ target: { value } });
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function jsonResp(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe("#14893 — website group link persistence, canonical/OG URL, and signed-in first-name prefill", () => {
  const origFetch = global.fetch;
  let host: DomNode;
  let root: Root | null = null;

  beforeAll(() => {
    jest
      .useFakeTimers({
        doNotFake: [
          "nextTick",
          "setImmediate",
          "clearImmediate",
          "setTimeout",
          "clearTimeout",
          "setInterval",
          "clearInterval",
          "queueMicrotask",
        ],
      })
      .setSystemTime(new Date("2026-12-05T19:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    localStorageShim.clear();
    listeners.clear();
    saveBetCheckAnswer("no");
    _resetFunnelQueueForTest();
    replaceStateSpy.mockClear();
    mockPathname = "/";
    locationObj.pathname = "/guess";
    locationObj.search = "";
    locationObj.hash = "";
    locationObj.href = "https://bainluck.com/guess";
    mockAuthState.user = null;
    mockAuthState.isAuthenticated = false;
    host = minimalDoc.createElement("div");
    minimalDoc.body.appendChild(host);
  });

  afterEach(async () => {
    global.fetch = origFetch;
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.parentNode?.removeChild?.(host);
  });

  it("(b) carries valid group, day, n, s, and #14758 share tags in canonical and openGraph.url, and drops invalid or extra params", async () => {
    expect(buildGuessSharePageUrl({ rawGroup: "grpfriend1", rawDay: "2026-12-05" })).toBe(
      "/guess?group=grpfriend1&day=2026-12-05",
    );
    expect(
      buildGuessSharePageUrl({
        rawGroup: "BAD!",
        rawDay: "not-a-day",
        rawName: "Kalshi",
        rawScore: "99999",
        maxScore: 250,
        rawUtmSource: "bad space",
        rawUtmMedium: "<script>",
        rawUtmCampaign: "bad tag",
        rawContentType: "bogus",
        rawItemId: "<script>",
      }),
    ).toBe("/guess");

    const expectedFullUrl =
      "/guess?group=grpfriend1&day=2026-12-05&n=Maya&s=165&utm_source=share&utm_medium=web&utm_campaign=game&content_type=game&item_id=2026-12-05";
    const meta = buildGuessShareMetadata({
      pack: DAILY_PACK,
      rawName: "Maya",
      rawScore: "165",
      rawDay: "2026-12-05",
      rawGroup: "grpfriend1",
      rawUtmSource: "share",
      rawUtmMedium: "web",
      rawUtmCampaign: "game",
      rawContentType: "game",
      rawItemId: "2026-12-05",
    });
    expect(meta.alternates).toEqual({ canonical: expectedFullUrl });
    expect(meta.openGraph?.url).toBe(expectedFullUrl);

    const bareMeta = buildGuessShareMetadata({ pack: DAILY_PACK });
    expect(bareMeta.alternates).toEqual({ canonical: "/guess" });
    expect(bareMeta.openGraph?.url).toBe("/guess");

    // Preview read via Next page generateMetadata (fails on master, which returns bare "/guess").
    const expectedNativeUrl =
      "/guess?group=grpfriend1&day=2026-12-05&n=Maya&s=165&utm_source=share&utm_medium=native&utm_campaign=game&content_type=game&item_id=2026-12-05";
    global.fetch = jest.fn(async () => jsonResp(200, { pack: DAILY_PACK })) as unknown as typeof fetch;
    const generated = await generateMetadata({
      searchParams: Promise.resolve({
        group: "grpfriend1",
        day: "2026-12-05",
        n: "Maya",
        s: "165",
        utm_source: "share",
        utm_medium: "native",
        utm_campaign: "game",
        content_type: "game",
        item_id: "2026-12-05",
        extra: "drop-me",
      } as Record<string, string>),
    });
    expect(generated.alternates).toEqual({ canonical: expectedNativeUrl });
    expect(generated.openGraph?.url).toBe(expectedNativeUrl);
  });

  it("(a) persists arriving group per day, preserves it in Play nav tabs, and restores it on bare /guess before card 1", async () => {
    savePendingGroup("2026-12-05", "grpalpha1");
    expect(loadPendingGroup("2026-12-05")).toBe("grpalpha1");
    expect(loadPendingGroup("2026-12-06")).toBeNull();
    expect(loadTodayPendingPlayHref(new Date("2026-12-05T19:00:00Z"))).toBe(
      "/guess?group=grpalpha1&day=2026-12-05",
    );

    // Clear and test full browser flow via GuessPageClient + nav bars.
    clearPendingGroup("2026-12-05");
    expect(loadTodayPendingPlayHref(new Date("2026-12-05T19:00:00Z"))).toBe("/guess");

    const fetchMock = jest.fn(async (input: RequestInfo | URL) => {
      const u = String(input);
      if (u.includes("/api/guess/today")) {
        return jsonResp(200, {
          day: "2026-12-05",
          today_day: "2026-12-05",
          is_today: true,
          edition_code: "p148",
          frozen_at: "2026-12-05T12:00:00Z",
          pack: DAILY_PACK,
        });
      }
      if (u.includes("/api/guess/groups/grpfriend1")) {
        return jsonResp(200, {
          day: "2026-12-05",
          edition_code: "p148",
          group_code: "grpfriend1",
          entries: [
            {
              entry_id: 11,
              nickname: "Maya",
              answers: DAILY_PACK.cards.map(() => 0),
              step_times: [10, 10, 10],
              points: 180,
              step_points: [60, 60, 60],
              total_time_seconds: 30,
            },
          ],
        });
      }
      if (u.includes("/api/guess/board")) {
        return jsonResp(200, { day: "2026-12-05", edition_code: "p148", steps: [], total_count: 1, page: 1, page_size: 20, total_pages: 1, entries: [], me: null });
      }
      if (u.includes("/api/guess/return-forecast")) {
        return jsonResp(200, { show_card: false, pct: null, basis: "" });
      }
      return jsonResp(404, {});
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    // 1) Visitor lands on friend's challenge link before playing card 1.
    locationObj.search = "?group=grpfriend1&day=2026-12-05";
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(React.createElement(GuessPageClient));
    });
    await flushUi();
    expect(loadPendingGroup("2026-12-05")).toBe("grpfriend1");
    expect(findByTestId(host, "earlier-players")?.textContent).toContain("Maya");
    await act(async () => {
      root?.unmount();
      root = null;
    });

    // 2) Visitor browses to Discover ("/") — DesktopNav and BottomNav Play links point at the kept group.
    const navHost = minimalDoc.createElement("div");
    minimalDoc.body.appendChild(navHost);
    await act(async () => {
      root = createRoot(navHost as unknown as Element);
      root.render(React.createElement(React.Fragment, null, React.createElement(DesktopNav), React.createElement(BottomNav)));
    });
    await flushUi();
    const playLinks = walk(navHost).filter(
      (node) => node.tagName?.toLowerCase() === "a" && (node.textContent ?? "").includes("Play"),
    );
    expect(playLinks).toHaveLength(2);
    for (const link of playLinks) {
      expect(link.href).toBe("/guess?group=grpfriend1&day=2026-12-05");
    }
    await act(async () => {
      root?.unmount();
      root = null;
    });
    navHost.parentNode?.removeChild?.(navHost);

    // 3) Visitor lands back on bare `/guess` (no query params) — kept group is restored and board reloads.
    locationObj.search = "";
    locationObj.href = "https://bainluck.com/guess";
    fetchMock.mockClear();
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(React.createElement(GuessPageClient));
    });
    await flushUi();
    expect(findByTestId(host, "earlier-players")?.textContent).toContain("Maya");
    expect(replaceStateSpy).toHaveBeenCalledWith(null, "", "/guess?group=grpfriend1&day=2026-12-05");
  });

  it("(d) offers signed-in visitor's first name without overriding remembered name or manual clears", async () => {
    expect(firstNameForGuessInput("Alex Bain", cleanDailyNickname, false)).toBe("Alex");
    expect(firstNameForGuessInput("  Maya-Lin Chen ", cleanDailyNickname, false)).toBe("Maya-Lin");
    expect(firstNameForGuessInput("You", cleanDailyNickname, false)).toBe("");
    expect(firstNameForGuessInput("alex@example.com", cleanDailyNickname, false)).toBe("");

    mockAuthState.isAuthenticated = true;
    mockAuthState.user = { uid: "u1", email: "jordan@example.com", displayName: "Jordan Lee", photoURL: null };

    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(React.createElement(ChanceGame, { pack: DAILY_PACK }));
    });
    await flushUi();
    const input = findByTestId(host, "name-input");
    expect(input?.value).toBe("Jordan");

    // Manual clear is not overwritten by the signed-in prefill effect.
    await act(async () => {
      if (input) setInputValue(input, "");
    });
    await flushUi();
    expect(findByTestId(host, "name-input")?.value).toBe("");

    // Stored last-player name wins over signed-in displayName.
    await act(async () => {
      root?.unmount();
      root = null;
    });
    saveLastPlayerName("Sam");
    await act(async () => {
      root = createRoot(host as unknown as Element);
      root.render(React.createElement(ChanceGame, { pack: DAILY_PACK }));
    });
    await flushUi();
    expect(findByTestId(host, "name-input")?.value).toBe("Sam");
  });
});
