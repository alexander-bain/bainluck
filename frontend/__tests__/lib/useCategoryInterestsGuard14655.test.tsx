import React from "react";

type EffectEntry = {
  deps: unknown[] | undefined;
  effect: () => void | (() => void);
  cleanup: void | (() => void);
  dirty: boolean;
};

function createHookHarness() {
  const states: unknown[] = [];
  const effects: EffectEntry[] = [];
  const memos: Array<{ deps: unknown[] | undefined; value: unknown }> = [];
  const refs: Array<{ current: unknown }> = [];
  let sIdx = 0;
  let eIdx = 0;
  let mIdx = 0;
  let rIdx = 0;

  function eq(a: unknown[] | undefined, b: unknown[] | undefined): boolean {
    if (!a || !b || a.length !== b.length) return false;
    return a.every((v, i) => Object.is(v, b[i]));
  }

  return {
    reset() {
      for (const e of effects) {
        if (typeof e.cleanup === "function") e.cleanup();
      }
      states.length = 0;
      effects.length = 0;
      memos.length = 0;
      refs.length = 0;
      sIdx = 0;
      eIdx = 0;
      mIdx = 0;
      rIdx = 0;
    },
    render<T>(fn: () => T): T {
      sIdx = 0;
      eIdx = 0;
      mIdx = 0;
      rIdx = 0;
      const res = fn();
      for (const e of effects) {
        if (!e.dirty) continue;
        e.dirty = false;
        if (typeof e.cleanup === "function") e.cleanup();
        e.cleanup = e.effect();
      }
      return res;
    },
    useState<T>(init: T | (() => T)): [T, (next: T | ((p: T) => T)) => void] {
      const idx = sIdx++;
      if (!(idx in states)) {
        states[idx] = typeof init === "function" ? (init as () => T)() : init;
      }
      const setter = (next: T | ((p: T) => T)) => {
        const prev = states[idx] as T;
        states[idx] = typeof next === "function" ? (next as (p: T) => T)(prev) : next;
      };
      return [states[idx] as T, setter];
    },
    useRef<T>(init: T): { current: T } {
      const idx = rIdx++;
      if (!(idx in refs)) refs[idx] = { current: init };
      return refs[idx] as { current: T };
    },
    useMemo<T>(fn: () => T, deps?: unknown[]): T {
      const idx = mIdx++;
      const prev = memos[idx];
      if (!prev || deps === undefined || !eq(prev.deps, deps)) {
        const value = fn();
        memos[idx] = { deps, value };
        return value;
      }
      return prev.value as T;
    },
    useCallback<T>(fn: T, deps?: unknown[]): T {
      const idx = mIdx++;
      const prev = memos[idx];
      if (!prev || deps === undefined || !eq(prev.deps, deps)) {
        memos[idx] = { deps, value: fn };
        return fn;
      }
      return prev.value as T;
    },
    useEffect(effect: () => void | (() => void), deps?: unknown[]) {
      const idx = eIdx++;
      const prev = effects[idx];
      if (!prev || deps === undefined || !eq(prev.deps, deps)) {
        effects[idx] = { deps, effect, cleanup: prev?.cleanup, dirty: true };
      }
    },
  };
}

const hookHarness = createHookHarness();
const mockFetchUserPreferences = jest.fn();
const mockUpdateSportAffinities = jest.fn();
let mockAuthState = {
  user: { uid: "user-14655" },
  isAuthenticated: true,
  isLoading: false,
  signOut: () => {},
};

jest.mock("react", () => {
  const actual = jest.requireActual("react");
  return {
    ...actual,
    useState: (init: unknown) => hookHarness.useState(init),
    useRef: (init: unknown) => hookHarness.useRef(init),
    useMemo: (fn: () => unknown, deps?: unknown[]) => hookHarness.useMemo(fn, deps),
    useCallback: (fn: unknown, deps?: unknown[]) => hookHarness.useCallback(fn, deps),
    useEffect: (fn: () => void | (() => void), deps?: unknown[]) => hookHarness.useEffect(fn, deps),
  };
});

jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => mockAuthState,
}));

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchUserPreferences: (...args: unknown[]) => mockFetchUserPreferences(...args),
  updateSportAffinities: (...args: unknown[]) => mockUpdateSportAffinities(...args),
}));

import { useCategoryInterests } from "@/hooks/useCategoryInterests";

describe("#14655 useCategoryInterests refuses to overwrite saved interests after read failure", () => {
  beforeEach(() => {
    jest.useFakeTimers();
    hookHarness.reset();
    mockFetchUserPreferences.mockReset();
    mockUpdateSportAffinities.mockReset().mockResolvedValue(undefined);
    mockAuthState = {
      user: { uid: "user-14655" },
      isAuthenticated: true,
      isLoading: false,
      signOut: () => {},
    };
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  test("failed preferences read sets loadError, blocks saves while errored, and saves merged set after retry recovers", async () => {
    mockFetchUserPreferences.mockRejectedValueOnce(new Error("503"));

    let latest = hookHarness.render(() => useCategoryInterests());
    expect(latest.isLoading).toBe(true);
    // Loading state itself must refuse saves before server read settles
    expect(latest.setInterest("baseball", 1.0)).toBe(false);

    await Promise.resolve();
    await Promise.resolve();

    latest = hookHarness.render(() => useCategoryInterests());
    expect(latest.isLoading).toBe(false);
    expect(latest.loadError).toBe(true);
    expect(latest.interests).toEqual({});

    expect(latest.setInterest("golf", 1.0)).toBe(false);

    jest.advanceTimersByTime(5000);
    await Promise.resolve();
    expect(mockUpdateSportAffinities).not.toHaveBeenCalled();

    // Retry succeeds and recovers stored NFL preference, then updating golf saves merged { nfl, golf }
    mockFetchUserPreferences.mockResolvedValueOnce({ sport_affinities: { nfl: 1.0 } });
    latest.retryLoad();
    hookHarness.render(() => useCategoryInterests());
    await Promise.resolve();
    await Promise.resolve();

    latest = hookHarness.render(() => useCategoryInterests());
    expect(latest.loadError).toBe(false);
    expect(latest.interests).toEqual({ nfl: 1.0 });

    expect(latest.setInterest("golf", 0.3)).toBe(true);
    jest.advanceTimersByTime(2500);
    await Promise.resolve();

    expect(mockUpdateSportAffinities).toHaveBeenCalledTimes(1);
    expect(mockUpdateSportAffinities).toHaveBeenCalledWith({ nfl: 1.0, golf: 0.3 });
  });

  test("preferences and sports pages render failed-read notice with Try again when loadError is true", async () => {
    const { minimalDom } = require("../helpers/minimalDom") as typeof import("../helpers/minimalDom");
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

    type DomNode = {
      tagName?: string;
      data?: string;
      nodeValue?: string;
      textContent: string;
      childNodes: DomNode[];
      [extra: string]: unknown;
    };
    const walk = (n: DomNode): DomNode[] => [n, ...(n.childNodes ?? []).flatMap(walk)];
    const visibleText = (n: DomNode): string =>
      !n.childNodes || n.childNodes.length === 0
        ? (n.data ?? n.nodeValue ?? n.textContent ?? "")
        : n.childNodes.map(visibleText).filter(Boolean).join(" ").replace(/\s+/g, " ").trim();

    const retryMock = jest.fn();
    let host!: DomNode;
    let root!: { render: (el: React.ReactElement) => void; unmount: () => void };
    let ReactLocal!: typeof React;
    jest.isolateModules(() => {
      jest.doMock("@/hooks", () => ({
        usePageTracking: () => {},
        useScrollDepth: () => {},
        useEngagementTime: () => {},
        usePinnedEvents: () => ({ pinnedIds: [], isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
        usePinnedFutures: () => ({ pinnedIds: [], isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
      }));
      jest.doMock("@/hooks/useCategoryInterests", () => ({
        ...jest.requireActual("@/hooks/useCategoryInterests"),
        useCategoryInterests: () => ({
          interests: {},
          setInterest: () => false,
          isLoading: false,
          loadError: true,
          retryLoad: retryMock,
        }),
      }));
      jest.doMock("next/navigation", () => ({
        useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
        useParams: () => ({}),
      }));
      jest.doMock("next/link", () => ({
        __esModule: true,
        default: ({ href, children }: { href: string; children: React.ReactNode }) =>
          React.createElement("a", { href }, children),
      }));
      jest.doMock("@/components/AuthProvider", () => ({
        useAuthContext: () => ({
          user: { uid: "u-err" },
          isAuthenticated: true,
          isLoading: false,
          signInWithGoogle: async () => {},
          signInWithApple: async () => {},
          signOut: async () => {},
        }),
      }));
      jest.doMock("@/components/Analytics/TelemetryPreferences", () => ({
        TelemetryPreferences: () => null,
      }));
      jest.doMock("@/lib/api", () => ({
        fetchUserPreferences: async () => ({ favorites: [] }),
        removeFavorite: async () => {},
        fetchEventsByIdsSettled: async () => ({ items: [], failedIds: [] }),
        fetchFuturesByIdsSettled: async () => ({ items: [], failedIds: [] }),
      }));
      jest.doMock("swr", () => ({
        __esModule: true,
        default: () => ({ data: undefined, error: undefined, isLoading: false, mutate: () => {} }),
      }));

      ReactLocal = require("react") as typeof React;
      const { createRoot } = require("react-dom/client") as {
        createRoot: (c: unknown) => { render: (el: React.ReactElement) => void; unmount: () => void };
      };
      const PrefsPage = (require("@/app/preferences/page") as { default: React.ComponentType }).default;
      host = (minimalDom.document as unknown as { createElement: (t: string) => DomNode }).createElement("div");
      root = createRoot(host);
      ReactLocal.act(() => {
        root.render(ReactLocal.createElement(PrefsPage));
      });
    });

    const prefsText = visibleText(host);
    expect(prefsText).toContain("Couldn't load your saved interests.");
    expect(prefsText).toContain("Try again");
    const tryAgainBtn = walk(host).find(
      (n) => n.tagName?.toLowerCase() === "button" && visibleText(n) === "Try again",
    );
    expect(tryAgainBtn).toBeDefined();
    const propsKey = Object.keys(tryAgainBtn!).find((k) => k.startsWith("__reactProps$"));
    await ReactLocal.act(async () => {
      (tryAgainBtn![propsKey!] as { onClick?: () => void }).onClick?.();
    });
    expect(retryMock).toHaveBeenCalledTimes(1);
    await ReactLocal.act(async () => {
      root.unmount();
    });

    const fs = require("fs");
    const path = require("path");
    const sportsSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/sports/page.tsx"),
      "utf8",
    );
    expect(sportsSrc).toContain("loadError: interestsLoadError");
    expect(sportsSrc).toContain("retryLoad: retryInterestsLoad");
    expect(sportsSrc).toContain("Couldn&apos;t load your saved interests.");
    expect(sportsSrc).toContain("Try again");
  });
});
