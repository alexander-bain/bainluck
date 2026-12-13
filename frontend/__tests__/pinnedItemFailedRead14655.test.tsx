/**
 * #14655 / Checker list 37 — followed/pinned games & markets preserve failed
 * individual reads with "Couldn't load." + "Try again" alongside healthy
 * siblings on `/my-stuff` (signed in and signed out) and `/preferences`.
 */

import React from "react";
import { minimalDom } from "./helpers/minimalDom";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type Auth = { user: { uid: string } | null; isAuthenticated: boolean; isLoading: boolean };
type Key = (string | number)[] | null;

interface DomNode {
  tagName?: string;
  data?: string;
  nodeValue?: string;
  textContent: string;
  childNodes: DomNode[];
  attributes?: Record<string, string>;
  getAttribute?: (name: string) => string | null;
  click?: () => void;
  [extra: string]: unknown;
}

const SIGNED_OUT: Auth = { user: null, isAuthenticated: false, isLoading: false };
const SIGNED_IN: Auth = { user: { uid: "acct-u1" }, isAuthenticated: true, isLoading: false };

const EVENT_OK = {
  id: 101,
  external_id: "ev-101",
  sport: "basketball_nba",
  home_team: "Boston Celtics",
  away_team: "Miami Heat",
  commence_time: "2024-06-12T00:00:00Z",
  status: "scheduled",
};

const EVENT_RECOVERED = {
  id: 102,
  external_id: "ev-102",
  sport: "basketball_nba",
  home_team: "Denver Nuggets",
  away_team: "Phoenix Suns",
  commence_time: "2024-06-12T02:00:00Z",
  status: "scheduled",
};

const FUTURES_OK = { id: 201, name: "NBA Champion 2024" };
const FUTURES_RECOVERED = { id: 202, name: "NFL Super Bowl Champion 2024" };

function walk(n: DomNode): DomNode[] {
  return [n, ...(n.childNodes ?? []).flatMap(walk)];
}

function visibleText(n: DomNode): string {
  if (!n.childNodes || n.childNodes.length === 0) {
    return n.data ?? n.nodeValue ?? n.textContent ?? "";
  }
  return n.childNodes
    .map(visibleText)
    .filter((s) => s.length > 0)
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
}

function makeResponse(ok: boolean, status: number, body: unknown): Response {
  return {
    ok,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
    headers: { get: () => null },
  } as unknown as Response;
}

describe("#14655 settled batch lookups in lib/api", () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    jest.resetModules();
  });

  it("keeps healthy items, records retryable failures in failedIds, and omits 404/410", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/events/101")) return makeResponse(true, 200, EVENT_OK);
      if (url.endsWith("/api/events/102")) return makeResponse(false, 500, { detail: "boom" });
      if (url.endsWith("/api/events/103")) return makeResponse(false, 404, { detail: "missing" });
      if (url.endsWith("/api/futures/201")) return makeResponse(true, 200, FUTURES_OK);
      if (url.endsWith("/api/futures/202")) throw new Error("network down");
      if (url.endsWith("/api/futures/203")) return makeResponse(false, 410, { detail: "retired" });
      throw new Error(`Unexpected fetch: ${url}`);
    }) as typeof fetch;

    /* eslint-disable @typescript-eslint/no-var-requires */
    const api = require("@/lib/api") as typeof import("@/lib/api");
    /* eslint-enable @typescript-eslint/no-var-requires */

    const eventsBatch = await api.fetchEventsByIdsSettled([101, 102, 103]);
    expect(eventsBatch.items.map((e) => e.id)).toEqual([101]);
    expect(eventsBatch.failedIds).toEqual([102]);
    expect((await api.fetchEventsByIds([101, 102])).map((e) => e.id)).toEqual([101]);

    const futuresBatch = await api.fetchFuturesByIdsSettled([201, 202, 203]);
    expect(futuresBatch.items.map((f) => f.id)).toEqual([201]);
    expect(futuresBatch.failedIds).toEqual([202]);
    expect((await api.fetchFuturesByIds([201, 202])).map((f) => f.id)).toEqual([201]);
  });
});

interface InteractiveWorld {
  auth: Auth;
  pinnedEvents: number[];
  pinnedFutures: number[];
  eventResponses: Record<number, { ok: boolean; status: number; body: unknown }>;
  futuresResponses: Record<number, { ok: boolean; status: number; body: unknown }>;
  cache: Map<string, unknown>;
}

function mountInteractivePage(
  pageModulePath: "@/app/preferences/page" | "@/app/my-stuff/page",
  world: InteractiveWorld,
) {
  let host!: DomNode;
  let root!: { unmount: () => void; render: (el: React.ReactElement) => void };
  let actFn!: (cb: () => Promise<void> | void) => Promise<void>;
  let PageComp!: React.ComponentType;
  const pendingFetchers = new Map<string, () => Promise<unknown>>();
  let rerender!: () => void;

  jest.isolateModules(() => {
    const mockFetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const evMatch = url.match(/\/api\/events\/(\d+)$/);
      if (evMatch) {
        const entry = world.eventResponses[Number(evMatch[1])];
        if (!entry) throw new Error(`Missing mock event ${evMatch[1]}`);
        return makeResponse(entry.ok, entry.status, entry.body);
      }
      const futMatch = url.match(/\/api\/futures\/(\d+)$/);
      if (futMatch) {
        const entry = world.futuresResponses[Number(futMatch[1])];
        if (!entry) throw new Error(`Missing mock future ${futMatch[1]}`);
        return makeResponse(entry.ok, entry.status, entry.body);
      }
      throw new Error(`Unexpected url ${url}`);
    });
    global.fetch = mockFetch as typeof fetch;

    const pinHook = (ids: number[]) => () => ({
      pinnedIds: ids,
      isPinned: (id: number) => ids.includes(id),
      togglePin: () => {},
      isMaxReached: false,
    });

    jest.doMock("@/hooks", () => ({
      useAnalytics: () => ({ trackEventCardClick: () => {} }),
      usePageTracking: () => {},
      useScrollDepth: () => {},
      useEngagementTime: () => {},
      usePinnedEvents: pinHook(world.pinnedEvents),
      usePinnedFutures: pinHook(world.pinnedFutures),
    }));
    jest.doMock("@/hooks/useCategoryInterests", () => ({
      ...jest.requireActual("@/hooks/useCategoryInterests"),
      useCategoryInterests: () => ({ interests: {}, setInterest: () => {}, isLoading: false }),
    }));
    jest.doMock("next/link", () => ({
      __esModule: true,
      default: ({ href, children }: { href: string; children: React.ReactNode }) =>
        React.createElement("a", { href }, children),
    }));
    jest.doMock("next/navigation", () => ({
      useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
      useParams: () => ({}),
    }));
    jest.doMock("@/components/AuthProvider", () => ({
      useAuthContext: () => ({
        ...world.auth,
        signInWithGoogle: async () => {},
        signInWithApple: async () => {},
        signOut: async () => {},
      }),
    }));
    jest.doMock("@/components/Analytics", () => ({
      useAnalyticsContext: () => ({ track: () => {} }),
    }));
    jest.doMock("@/components/Analytics/TelemetryPreferences", () => ({
      TelemetryPreferences: () => null,
    }));
    jest.doMock("@/components/AccountPitchCard", () => ({
      __esModule: true,
      default: () => null,
    }));
    jest.doMock("@/components/ErrorBoundary", () => ({
      __esModule: true,
      default: ({ children }: { children: React.ReactNode }) => children,
    }));
    jest.doMock("@/lib/myStuffTelemetry", () => ({
      classifyMyStuffOutcome: () => "success",
      reportMyStuffTelemetry: () => {},
    }));
    jest.doMock("@/components/EventCard", () => ({
      __esModule: true,
      default: ({ event }: { event: { id: number; home_team: string } }) =>
        React.createElement("a", { href: `/event/${event.id}` }, event.home_team),
    }));
    jest.doMock("@/components/FuturesCard", () => ({
      __esModule: true,
      default: ({ market }: { market: { id: number; name: string } }) =>
        React.createElement("a", { href: `/futures/${market.id}` }, market.name),
    }));

    const actualApi = jest.requireActual("@/lib/api") as typeof import("@/lib/api");
    jest.doMock("@/lib/api", () => ({
      ...actualApi,
      fetchUserPreferences: async () => ({ favorites: [] }),
      removeFavorite: async () => {},
      fetchFeed: async () => ({
        items: [],
        matched_teams: ["Boston Celtics"],
        personalization: { team_count: 1 },
      }),
      fetchMyTeamFutures: async () => ({ items: [] }),
    }));

    jest.doMock("swr", () => ({
      __esModule: true,
      default: (key: Key, fetcher: () => Promise<unknown>) => {
        const keyStr = key ? JSON.stringify(key) : null;
        if (keyStr) pendingFetchers.set(keyStr, fetcher);
        const mutate = async () => {
          if (!keyStr) return undefined;
          const next = await fetcher();
          world.cache.set(keyStr, next);
          await actFn(async () => {
            root.render(React.createElement(PageComp));
          });
          return next;
        };
        return {
          data: keyStr ? world.cache.get(keyStr) : undefined,
          error: undefined,
          isLoading: false,
          mutate,
        };
      },
    }));

    /* eslint-disable @typescript-eslint/no-var-requires */
    const ReactLocal = require("react") as typeof React;
    const act = ReactLocal.act;
    const { createRoot } = require("react-dom/client") as {
      createRoot: (container: unknown) => {
        render: (el: React.ReactElement) => void;
        unmount: () => void;
      };
    };
    PageComp = (require(pageModulePath) as { default: React.ComponentType }).default;
    /* eslint-enable @typescript-eslint/no-var-requires */
    actFn = act;
    host = (
      minimalDom.document as unknown as {
        createElement: (tag: string) => DomNode;
      }
    ).createElement("div");
    root = createRoot(host);
    rerender = () => {
      root.render(ReactLocal.createElement(PageComp));
    };
  });

  const settle = async () => {
    await actFn(async () => {
      rerender();
    });
    for (const [k, f] of Array.from(pendingFetchers.entries())) {
      if (!world.cache.has(k)) {
        world.cache.set(k, await f());
      }
    }
    await actFn(async () => {
      rerender();
    });
  };

  const findButtonOnClick = (label: string) => {
    const btn = walk(host).find(
      (n) => n.tagName?.toLowerCase() === "button" && visibleText(n) === label,
    );
    if (!btn) return undefined;
    const propsKey = Object.keys(btn).find((k) => k.startsWith("__reactProps$"));
    return propsKey
      ? (btn[propsKey] as { onClick?: () => void }).onClick
      : undefined;
  };

  const countButtons = (label: string) =>
    walk(host).filter((n) => n.tagName?.toLowerCase() === "button" && visibleText(n) === label).length;

  return {
    settle,
    text: () => visibleText(host),
    retryButtonCount: () => countButtons("Try again"),
    clickRetry: async () => {
      const onClick = findButtonOnClick("Try again");
      if (!onClick) throw new Error(`Expected 'Try again' button; got: ${visibleText(host)}`);
      await actFn(async () => {
        onClick();
        await Promise.resolve();
        await Promise.resolve();
      });
    },
    unmount: () => {
      void actFn(() => {
        root.unmount();
      });
    },
  };
}

describe("#14655 followed/pinned failed reads stay listed with retry", () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    jest.resetModules();
  });

  it("/preferences preserves healthy pinned sibling beside failed read and recovers on retry", async () => {
    const world: InteractiveWorld = {
      auth: SIGNED_OUT,
      pinnedEvents: [101, 102],
      pinnedFutures: [201, 202],
      eventResponses: {
        101: { ok: true, status: 200, body: EVENT_OK },
        102: { ok: false, status: 500, body: { detail: "err" } },
      },
      futuresResponses: {
        201: { ok: true, status: 200, body: FUTURES_OK },
        202: { ok: true, status: 200, body: FUTURES_RECOVERED },
      },
      cache: new Map(),
    };
    const app = mountInteractivePage("@/app/preferences/page", world);
    await app.settle();

    expect(app.text()).toContain("Boston Celtics");
    expect(app.text()).toContain("NBA Champion 2024");
    expect(app.text()).toContain("1 pinned item couldn't load.");
    expect(app.retryButtonCount()).toBe(1);

    world.eventResponses[102] = { ok: true, status: 200, body: EVENT_RECOVERED };
    await app.clickRetry();

    expect(app.text()).toContain("Boston Celtics");
    expect(app.text()).toContain("Denver Nuggets");
    expect(app.text()).not.toContain("couldn't load.");
    app.unmount();
  }, 15000);

  it("collapses multiple failed pinned reads into one counted notice across game and market batches", async () => {
    const world: InteractiveWorld = {
      auth: SIGNED_OUT,
      pinnedEvents: [101, 102],
      pinnedFutures: [201, 202],
      eventResponses: {
        101: { ok: true, status: 200, body: EVENT_OK },
        102: { ok: false, status: 500, body: { detail: "err" } },
      },
      futuresResponses: {
        201: { ok: true, status: 200, body: FUTURES_OK },
        202: { ok: false, status: 503, body: { detail: "err" } },
      },
      cache: new Map(),
    };
    const app = mountInteractivePage("@/app/my-stuff/page", world);
    await app.settle();

    expect(app.text()).toContain("Boston Celtics");
    expect(app.text()).toContain("NBA Champion 2024");
    expect(app.text()).toContain("2 pinned items couldn't load.");
    expect(app.retryButtonCount()).toBe(1);

    world.eventResponses[102] = { ok: true, status: 200, body: EVENT_RECOVERED };
    world.futuresResponses[202] = { ok: true, status: 200, body: FUTURES_RECOVERED };
    await app.clickRetry();

    expect(app.text()).toContain("Denver Nuggets");
    expect(app.text()).toContain("NFL Super Bowl Champion 2024");
    expect(app.text()).not.toContain("couldn't load.");
    app.unmount();
  }, 15000);

  it("signed-out /my-stuff keeps failed item notice beside healthy sibling and recovers on retry", async () => {
    const world: InteractiveWorld = {
      auth: SIGNED_OUT,
      pinnedEvents: [101, 102],
      pinnedFutures: [],
      eventResponses: {
        101: { ok: true, status: 200, body: EVENT_OK },
        102: { ok: false, status: 503, body: { detail: "unavailable" } },
      },
      futuresResponses: {},
      cache: new Map(),
    };
    const app = mountInteractivePage("@/app/my-stuff/page", world);
    await app.settle();

    expect(app.text()).toContain("Boston Celtics");
    expect(app.text()).toContain("1 pinned item couldn't load.");
    expect(app.retryButtonCount()).toBe(1);

    world.eventResponses[102] = { ok: true, status: 200, body: EVENT_RECOVERED };
    await app.clickRetry();

    expect(app.text()).toContain("Denver Nuggets");
    expect(app.text()).not.toContain("couldn't load.");
    app.unmount();
  }, 15000);

  it("signed-in /my-stuff keeps Pinned section visible when its lone pinned market fails and recovers on retry", async () => {
    const world: InteractiveWorld = {
      auth: SIGNED_IN,
      pinnedEvents: [],
      pinnedFutures: [202],
      eventResponses: {},
      futuresResponses: {
        202: { ok: false, status: 500, body: { detail: "fail" } },
      },
      cache: new Map(),
    };
    const app = mountInteractivePage("@/app/my-stuff/page", world);
    await app.settle();

    expect(app.text()).toContain("Pinned");
    expect(app.text()).toContain("1 pinned item couldn't load.");
    expect(app.retryButtonCount()).toBe(1);

    world.futuresResponses[202] = { ok: true, status: 200, body: FUTURES_RECOVERED };
    await app.clickRetry();

    expect(app.text()).toContain("NFL Super Bowl Champion 2024");
    expect(app.text()).not.toContain("couldn't load.");
    app.unmount();
  }, 15000);

  it("signed-in /my-stuff keeps healthy sibling beside failed pinned game and recovers on retry", async () => {
    const world: InteractiveWorld = {
      auth: SIGNED_IN,
      pinnedEvents: [101, 102],
      pinnedFutures: [],
      eventResponses: {
        101: { ok: true, status: 200, body: EVENT_OK },
        102: { ok: false, status: 500, body: { detail: "fail" } },
      },
      futuresResponses: {},
      cache: new Map(),
    };
    const app = mountInteractivePage("@/app/my-stuff/page", world);
    await app.settle();

    expect(app.text()).toContain("Pinned");
    expect(app.text()).toContain("Boston Celtics");
    expect(app.text()).toContain("1 pinned item couldn't load.");
    expect(app.retryButtonCount()).toBe(1);

    world.eventResponses[102] = { ok: true, status: 200, body: EVENT_RECOVERED };
    await app.clickRetry();

    expect(app.text()).toContain("Denver Nuggets");
    expect(app.text()).not.toContain("couldn't load.");
    app.unmount();
  }, 15000);
});
