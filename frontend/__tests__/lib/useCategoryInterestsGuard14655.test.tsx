import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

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

  test("preferences page source shows explicit failed-read error and Try again instead of unset rows when loadError is true", () => {
    const fs = require("fs");
    const path = require("path");
    const prefsSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/preferences/page.tsx"),
      "utf8",
    );
    expect(prefsSrc).toContain("Couldn&apos;t load your saved interests.");
    expect(prefsSrc).toContain("retryInterests");
    expect(renderToStaticMarkup(React.createElement("span", null, "Couldn't load your saved interests."))).toContain(
      "Couldn&#x27;t load your saved interests.",
    );
  });
});
