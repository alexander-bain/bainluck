/**
 * Ruling 480: A — Browse by category opens on biggest markets first and exposes
 * an "Ending soon" segmented switch that switches to `sort=soonest`.
 */

import { readFileSync } from "fs";
import { join } from "path";
import React from "react";

type EffectEntry = {
  deps: unknown[] | undefined;
  effect: () => void | (() => void);
  cleanup: void | (() => void);
  dirty: boolean;
};

const harness = (() => {
  const states: unknown[] = [];
  const effects: EffectEntry[] = [];
  const refs: Array<{ current: unknown }> = [];
  let sIdx = 0;
  let eIdx = 0;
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
      refs.length = 0;
      sIdx = 0;
      eIdx = 0;
      rIdx = 0;
    },
    render<T>(fn: () => T): T {
      sIdx = 0;
      eIdx = 0;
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
    useCallback<T>(fn: T): T {
      return fn;
    },
    useEffect(effect: () => void | (() => void), deps?: unknown[]) {
      const idx = eIdx++;
      const prev = effects[idx];
      if (!prev || deps === undefined || !eq(prev.deps, deps)) {
        effects[idx] = { deps, effect, cleanup: prev?.cleanup, dirty: true };
      }
    },
  };
})();

const swrCalls: Array<{ key: unknown[]; data: unknown }> = [];
let swrMockResponse: { items: Array<{ id: number; name: string; llm_sport_category: string | null; source: string | null; resolution_date: string | null; top_outcomes: never[]; outcome_count: number }>; total: number; limit: number; offset: number; has_more: boolean } | undefined;

jest.mock("react", () => {
  const actual = jest.requireActual("react");
  return {
    ...actual,
    useState: (init: unknown) => harness.useState(init),
    useRef: (init: unknown) => harness.useRef(init),
    useCallback: (fn: unknown) => harness.useCallback(fn),
    useEffect: (fn: () => void | (() => void), deps?: unknown[]) => harness.useEffect(fn, deps),
  };
});

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown[], fetcher: () => Promise<unknown>) => {
    void fetcher();
    swrCalls.push({ key, data: swrMockResponse });
    return { data: swrMockResponse, isLoading: false };
  },
}));

import { CategoryMarkets } from "../../components/CategoryBrowser";
import * as api from "../../lib/api";

function findElements(
  node: unknown,
  predicate: (el: { type: unknown; props: Record<string, unknown> }) => boolean,
  acc: Array<{ type: unknown; props: Record<string, unknown> }> = [],
) {
  if (node == null || typeof node !== "object") return acc;
  if (Array.isArray(node)) {
    for (const child of node) findElements(child, predicate, acc);
    return acc;
  }
  const el = node as { type?: unknown; props?: Record<string, unknown> };
  if (el.props) {
    if (predicate({ type: el.type, props: el.props })) {
      acc.push({ type: el.type, props: el.props });
    }
    if (el.props.children) {
      findElements(el.props.children, predicate, acc);
    }
  }
  return acc;
}

describe("CategoryBrowser sort switch (Ruling 480: A)", () => {
  beforeEach(() => {
    harness.reset();
    swrCalls.length = 0;
    swrMockResponse = {
      items: [
        {
          id: 1,
          name: "Fed decision in December?",
          llm_sport_category: "economics",
          source: "kalshi",
          resolution_date: "2026-12-10T19:00:00Z",
          top_outcomes: [],
          outcome_count: 4,
        },
      ],
      total: 4974,
      limit: 20,
      offset: 0,
      has_more: true,
    };
    jest.restoreAllMocks();
  });

  test("fetchFuturesBrowse forwards sort=soonest and omits sort on biggest default", async () => {
    const origFetch = global.fetch;
    const mockFetch = jest.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(
          JSON.stringify({ items: [], total: 0, limit: 20, offset: 0, has_more: false }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    global.fetch = mockFetch as unknown as typeof fetch;

    try {
      await api.fetchFuturesBrowse({ category: "economics", limit: 20, offset: 0 });
      expect(mockFetch.mock.calls[0][0]).toContain("/api/futures/browse?category=economics&limit=20");
      expect(mockFetch.mock.calls[0][0]).not.toContain("sort=");

      await api.fetchFuturesBrowse({ category: "economics", sort: "soonest", limit: 20, offset: 0 });
      expect(mockFetch.mock.calls[1][0]).toContain("sort=soonest");
    } finally {
      global.fetch = origFetch;
    }
  });

  test("CategoryMarkets opens on Biggest and toggles to Ending soon", () => {
    const browseSpy = jest.spyOn(api, "fetchFuturesBrowse").mockResolvedValue(swrMockResponse!);

    let tree = harness.render(() => CategoryMarkets({ category: "economics", onClose: () => {} }));
    expect(browseSpy).toHaveBeenCalledWith({
      category: "economics",
      q: undefined,
      sort: undefined,
      limit: 20,
      offset: 0,
    });
    expect(swrCalls[0].key).toEqual(["futures-browse", "economics", 0, "", "biggest"]);

    const buttons = findElements(tree, (el) => el.type === "button" && typeof el.props["aria-pressed"] === "boolean");
    expect(buttons).toHaveLength(2);
    expect(buttons[0].props.children).toBe("Biggest");
    expect(buttons[0].props["aria-pressed"]).toBe(true);
    expect(buttons[1].props.children).toBe("Ending soon");
    expect(buttons[1].props["aria-pressed"]).toBe(false);

    // Click "Ending soon"
    (buttons[1].props.onClick as () => void)();
    tree = harness.render(() => CategoryMarkets({ category: "economics", onClose: () => {} }));
    expect(browseSpy).toHaveBeenLastCalledWith({
      category: "economics",
      q: undefined,
      sort: "soonest",
      limit: 20,
      offset: 0,
    });
    expect(swrCalls[1].key).toEqual(["futures-browse", "economics", 0, "", "soonest"]);

    const updatedButtons = findElements(
      tree,
      (el) => el.type === "button" && typeof el.props["aria-pressed"] === "boolean",
    );
    expect(updatedButtons[0].props["aria-pressed"]).toBe(false);
    expect(updatedButtons[1].props["aria-pressed"]).toBe(true);
  });

  test("CategoryBrowser uses only light-mode design tokens", () => {
    const src = readFileSync(join(__dirname, "../../components/CategoryBrowser.tsx"), "utf8");
    expect(src).not.toMatch(/dark:|bg-slate-|bg-gray-900/);
  });
});
