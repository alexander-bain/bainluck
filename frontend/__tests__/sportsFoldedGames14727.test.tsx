/** @jest-environment jsdom */

/**
 * #14727 (rulings 267: A, 268: A and 645) — the Sports page folds the games of
 * small leagues behind one row at the end of Live Now and of Upcoming.
 *
 * The page is rendered for real over a made-up feed, with a fixed clock. Every
 * test holds both directions: the marked games are not on the page until the row
 * is pressed, AND the game beside them is.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import type { FeedItem } from "@/lib/types";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const NOW = Date.UTC(2020, 1, 14, 2, 30);
const HOUR = 60 * 60 * 1000;
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();

/** What the page's four reads return. `undefined` is "still on its way". */
const reads: { feed: unknown; finished: unknown; grouped: unknown } = {
  feed: undefined,
  finished: undefined,
  grouped: undefined,
};

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: readonly string[] | string | null) => {
    const name = Array.isArray(key) ? key[0] : key;
    const data =
      name === "feed-sports-anon"
        ? reads.feed
        : name === "feed-sports-finished-anon"
          ? reads.finished
          : name === "grouped-feed-anon"
            ? reads.grouped
            : undefined;
    return { data, error: undefined, isLoading: data === undefined, mutate: () => undefined };
  },
}));

const mockFetchFeed = jest.fn();
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  __esModule: true,
  fetchFeed: (...args: unknown[]) => mockFetchFeed(...args),
}));
jest.mock("@/hooks", () => ({
  __esModule: true,
  useAnalytics: () => ({ track: () => undefined }),
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));
jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useAuthContext: () => ({ user: null, isAuthenticated: false }),
  useOptionalAuthContext: () => null,
}));
jest.mock("@/hooks/useCategoryInterests", () => ({
  ...jest.requireActual("@/hooks/useCategoryInterests"),
  __esModule: true,
  useCategoryInterests: () => ({
    interests: {},
    setInterest: () => true,
    loadError: null,
    retryLoad: () => undefined,
  }),
}));
jest.mock("@/hooks/useDiscoverPriceStream", () => ({
  __esModule: true,
  useDiscoverPriceStream: (groups: unknown[]) => ({
    items: groups,
    setPriceVisibility: () => undefined,
  }),
}));
jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => undefined }),
}));
jest.mock("@/components/motion", () => {
  const react = jest.requireActual("react");
  const div = react.forwardRef(
    (
      { initial: _i, animate: _a, transition: _t, ...rest }: Record<string, unknown>,
      ref: unknown,
    ) => react.createElement("div", { ...rest, ref }),
  );
  div.displayName = "motion.div";
  return { __esModule: true, motion: { div } };
});
jest.mock("@/components/LeagueChips", () => ({ __esModule: true, default: () => null }));
jest.mock("@/components/OnboardingBanner", () => ({ __esModule: true, default: () => null }));

const SportsPage = require("@/app/sports/page").default;
const { buildFinishedSection } = require("@/lib/sports/finishedSection");

type Game = { id: number; sport: string; name: string | null; away: string; tucked?: boolean };

function game({ id, sport, name, away, tucked }: Game, over: Record<string, unknown> = {}): FeedItem {
  return {
    type: "event",
    score: 50,
    data: {
      id,
      external_id: `x-${id}`,
      sport,
      sport_name: name,
      home_team: `${away} Hosts`,
      away_team: away,
      commence_time: at(-1),
      status: "live",
      home_score: 2,
      away_score: 1,
      current_odds: { home_probability: 0.6, away_probability: 0.4 },
      ...(tucked ? { sports_all_tucked: true } : {}),
      ...over,
    },
  } as unknown as FeedItem;
}

const NHL = { sport: "icehockey_nhl", name: "NHL" };
const AHL = { sport: "icehockey_ahl", name: "AHL", tucked: true };
const LIIGA = { sport: "icehockey_liiga", name: "Liiga", tucked: true };
const SOON = { status: "scheduled", commence_time: at(3), home_score: null, away_score: null };

const feedOf = (items: FeedItem[], has_more = false) => ({
  items,
  total: items.length,
  limit: 20,
  offset: 0,
  has_more,
});

let container: HTMLDivElement;
let root: Root;
let observed: Element[];

beforeEach(() => {
  jest.spyOn(Date, "now").mockReturnValue(NOW);
  observed = [];
  (globalThis as Record<string, unknown>).IntersectionObserver = class {
    observe(node: Element) {
      observed.push(node);
    }
    disconnect() {}
  };
  mockFetchFeed.mockReset();
  reads.finished = feedOf([]);
  reads.grouped = { feed: [] };
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  jest.restoreAllMocks();
});

const paint = () => act(() => root.render(<SportsPage />));
const show = (items: FeedItem[]) => {
  reads.feed = feedOf(items);
  paint();
};
const rows = () =>
  [...container.querySelectorAll<HTMLButtonElement>('[data-testid="tucked-games-row"]')];
const cardLinks = () =>
  [...container.querySelectorAll('[data-testid="sports-card"] a')].map((a) => a.getAttribute("href"));
const press = (button: HTMLButtonElement) => act(() => button.click());

describe("the Sports page folds small leagues away (#14727)", () => {
  test("an NHL game is drawn; two marked hockey games wait behind '2 more live games'", () => {
    show([
      game({ id: 1, away: "Lanterns", ...NHL }),
      game({ id: 2, away: "Kettles", ...AHL }),
      game({ id: 3, away: "Pinecones", ...LIIGA }),
    ]);

    expect(cardLinks()).toEqual(["/events/1"]);
    expect(container.textContent).not.toContain("Kettles");
    expect(container.textContent).not.toContain("Pinecones");
    expect(rows().map((r) => r.textContent)).toEqual(["2 more live gamesAHL, Liiga"]);
    expect(rows()[0].getAttribute("aria-expanded")).toBe("false");
  });

  test("a press draws them in place, in served order; Hide puts them away again", () => {
    show([
      game({ id: 1, away: "Lanterns", ...NHL }),
      game({ id: 2, away: "Kettles", ...AHL }),
      game({ id: 3, away: "Pinecones", ...LIIGA }),
    ]);

    press(rows()[0]);
    expect(cardLinks()).toEqual(["/events/1", "/events/2", "/events/3"]);
    expect(rows()[0].getAttribute("aria-expanded")).toBe("true");
    expect(rows()[0].textContent).toBe("2 more live games · AHL, LiigaHide");
    const block = document.getElementById(rows()[0].getAttribute("aria-controls") ?? "");
    expect(block?.querySelectorAll('[data-testid="sports-card"]')).toHaveLength(2);

    press(rows()[0]);
    expect(cardLinks()).toEqual(["/events/1"]);
  });

  test("a feed refresh does not shut a row the reader opened, and one section's row is its own", () => {
    const items = [
      game({ id: 1, away: "Lanterns", ...NHL }),
      game({ id: 2, away: "Kettles", ...AHL }),
      game({ id: 4, away: "Otters", ...NHL }, SOON),
      game({ id: 5, away: "Magpies", ...LIIGA }, SOON),
    ];
    show(items);
    expect(rows().map((r) => r.textContent)).toEqual([
      "1 more live gameAHL",
      "1 more upcoming gameLiiga",
    ]);

    press(rows()[0]);
    expect(container.textContent).toContain("Kettles");
    expect(container.textContent).not.toContain("Magpies");

    show([...items]);
    expect(container.textContent).toContain("Kettles");
    expect(container.textContent).not.toContain("Magpies");
  });

  test("a mix of sports has no noun, so a tennis match is never called a game", () => {
    show([
      game({ id: 1, away: "Lanterns", ...NHL }),
      game({ id: 2, away: "Kettles", ...AHL }),
      game({ id: 6, away: "Avery Longmeadow", sport: "tennis_challenger", name: "Challenger tennis", tucked: true }),
    ]);
    expect(rows()[0].textContent).toBe("2 more liveAHL, Challenger tennis");
  });

  test("a section with only marked games keeps its heading, with the row right under it", () => {
    show([game({ id: 2, away: "Kettles", ...AHL }), game({ id: 3, away: "Pinecones", ...LIIGA })]);

    expect(cardLinks()).toEqual([]);
    expect([...container.querySelectorAll("h2")].map((h) => h.textContent)).toEqual(["Live Now"]);
    expect(rows()[0].textContent).toBe("2 more live gamesAHL, Liiga");
  });

  test("a feed without the mark is drawn exactly as before: every game, no row", () => {
    show([
      game({ id: 1, away: "Lanterns", ...NHL }),
      game({ id: 2, away: "Kettles", ...AHL, tucked: false }),
    ]);
    expect(cardLinks()).toEqual(["/events/1", "/events/2"]);
    expect(rows()).toEqual([]);
  });

  test("four or more leagues: the two with the most games are named, the rest counted", () => {
    show([
      game({ id: 2, away: "Kettles", ...LIIGA }),
      game({ id: 3, away: "Pinecones", ...AHL }),
      game({ id: 4, away: "Magpies", ...AHL }),
      game({ id: 5, away: "Otters", sport: "icehockey_mestis", name: "Mestis", tucked: true }),
      game({ id: 6, away: "Herons", sport: "icehockey_khl", name: "KHL", tucked: true }),
    ]);
    expect(rows()[0].textContent).toBe("5 more live gamesAHL, Liiga, and 2 more");
  });

  test("a small league's playoff game is not lifted into Top Games; the NHL's is", () => {
    const playoff = { ...SOON, event_tags: ["importance:playoff"] };
    show([
      game({ id: 3, away: "Pinecones", ...LIIGA }, playoff),
      game({ id: 1, away: "Lanterns", ...NHL }, playoff),
    ]);
    expect([...container.querySelectorAll("h2")].map((h) => h.textContent)).toEqual([
      "Top Games",
      "Upcoming",
    ]);
    expect(cardLinks()).toEqual(["/events/1"]);
    expect(rows().map((r) => r.textContent)).toEqual(["1 more upcoming gameLiiga"]);
  });

  test("Finished: a small league's game with no reported result takes no row, its real final goes last", () => {
    const final = { status: "completed", commence_time: at(-5) };
    const unreported = { status: "suspended", commence_time: at(-6), home_score: null, away_score: null };
    const nhlFinal = game({ id: 1, away: "Lanterns", ...NHL }, { ...final, ended_at: at(-3) });
    const ahlFinal = game({ id: 2, away: "Kettles", ...AHL }, { ...final, ended_at: at(-1) });
    const liigaUnreported = game({ id: 3, away: "Pinecones", ...LIIGA }, unreported);
    const nhlUnreported = game({ id: 4, away: "Otters", ...NHL }, unreported);

    const { shown, dropped } = buildFinishedSection(
      [liigaUnreported, ahlFinal, nhlFinal, nhlUnreported],
      NOW,
    );
    expect(shown.map((i: FeedItem) => (i.data as { id: number }).id)).toEqual([1, 4, 2]);
    expect(dropped).toEqual([
      { item: liigaUnreported, reason: "finished_small_league_no_result" },
    ]);
  });

  test("the end card counts every game on the page, so it agrees with the folded row above it", () => {
    show([
      game({ id: 1, away: "Lanterns", ...NHL }),
      game({ id: 2, away: "Kettles", ...AHL }),
      game({ id: 3, away: "Pinecones", ...LIIGA }),
    ]);
    const endCard = () =>
      container.querySelector('[data-testid="discover-empty-state"]')?.textContent ?? "";
    // It goes on to say "that is every market in your feed", so a shut row may
    // not be left out of the number.
    expect(endCard()).toContain("3 cards explored");
    press(rows()[0]);
    expect(endCard()).toContain("3 cards explored");
  });

  test("with only folded games the end card still gives their number", () => {
    show([game({ id: 2, away: "Kettles", ...AHL }), game({ id: 3, away: "Pinecones", ...LIIGA })]);
    const card = container.querySelector('[data-testid="discover-empty-state"]');
    expect(card?.textContent).toContain("2 cards explored");
    expect(card?.getAttribute("data-empty-state-name")).toBe("end-of-feed");
  });

  test("the scroll marker is watched as soon as it is drawn, so a short page keeps loading", () => {
    // The marker waits for the results and props reads. Folding shortens the
    // page, so a marker nobody watches would leave it short until the next poll.
    reads.feed = feedOf([game({ id: 2, away: "Kettles", ...AHL })], true);
    reads.finished = undefined;
    reads.grouped = undefined;
    paint();
    expect(observed.filter((n) => n.getAttribute("aria-hidden") === "true")).toHaveLength(0);

    reads.finished = feedOf([]);
    reads.grouped = { feed: [] };
    paint();
    expect(observed.filter((n) => n.getAttribute("aria-hidden") === "true")).toHaveLength(1);
  });
});
