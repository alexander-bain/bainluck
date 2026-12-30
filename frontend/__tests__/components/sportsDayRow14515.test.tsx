/**
 * @jest-environment jsdom
 */
/**
 * #14515 (584: B, 593) — the Sports page's row of days, drawn through the real page.
 *
 * Both directions: Today never asks for a day's list and looks as it did; another
 * day draws every game it was sent, once, and says so when the read failed.
 */

import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import { TextEncoder as NodeTextEncoder } from "util";
import type { FeedItem, SportsDayResponse } from "@/lib/types";
import {
  SPORTS_DAY_SEARCH_ROW,
  sportsDayClosingLine,
  sportsDayLeagues,
  sportsDayPills,
} from "@/lib/sports/dayRow";

const mockFetchFeed = jest.fn();
const mockFetchSportsDay = jest.fn();
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFeed: (...args: unknown[]) => mockFetchFeed(...args),
  fetchSportsDay: (...args: unknown[]) => mockFetchSportsDay(...args),
  fetchGroupedFeed: () => Promise.resolve({ feed: [], total: 0, limit: 20, offset: 0 }),
  fetchSportHierarchy: () => Promise.resolve({ sports: [] }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
jest.mock("next/dynamic", () => ({
  __esModule: true,
  default: () =>
    function Overlay({ isOpen }: { isOpen?: boolean }) {
      return isOpen ? <div data-testid="search-overlay" /> : null;
    },
}));
jest.mock("@/components/AuthProvider", () => {
  const signedOut = { user: null, isAuthenticated: false, isLoading: false };
  return { useAuthContext: () => signedOut, useOptionalAuthContext: () => signedOut };
});
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: jest.fn() }) }));
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));
jest.mock("@/hooks", () => ({
  useAnalytics: () => ({ track: jest.fn() }),
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));
jest.mock("@/hooks/useCategoryInterests", () => ({
  useCategoryInterests: () => ({ interests: {}, setInterest: jest.fn(), loadError: null, retryLoad: jest.fn() }),
  stepUp: (n: number) => n,
  stepDown: (n: number) => n,
}));
jest.mock("@/hooks/useDiscoverPriceStream", () => ({
  useDiscoverPriceStream: (groups: unknown[]) => ({ items: groups, setPriceVisibility: () => undefined }),
}));

import SportsPage from "@/app/sports/page";
import SportsDayRow from "@/components/sports/SportsDayRow";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

/** Friday, Feb 14, 2020, 6 PM. */
const NOW = new Date(2020, 1, 14, 18);

function game(id: number, sport: string, sportName: string, home: string, away: string, more: object = {}, score = 50) {
  return {
    type: "event",
    score,
    reason: "",
    headline: null,
    data: {
      id,
      external_id: `made-up-${id}`,
      sport,
      sport_name: sportName,
      home_team: home,
      away_team: away,
      commence_time: "2020-02-15T03:00:00Z",
      status: "scheduled",
      home_score: null,
      away_score: null,
      current_odds: { home_probability: 0.6, away_probability: 0.4 },
      ...more,
    },
  } as unknown as FeedItem;
}
const final = (home_score: number, away_score: number) => ({
  status: "completed",
  commence_time: "2020-02-13T20:00:00Z",
  ended_at: "2020-02-13T22:40:00Z",
  home_score,
  away_score,
});

const TODAY = game(1, "basketball_nba", "NBA", "Harbor Gulls", "Pine Owls");
const YESTERDAY = [
  game(11, "icehockey_nhl", "NHL", "Lake Comets", "Red Foxes", final(4, 2), 70),
  game(12, "basketball_nba", "NBA", "Harbor Gulls", "Stone Bears", final(101, 99), 60),
  game(13, "basketball_nba", "NBA", "Pine Owls", "Sand Sharks", final(88, 97), 90),
];

function day(iso: string, items: FeedItem[], more: Partial<SportsDayResponse> = {}): SportsDayResponse {
  return { day: iso, day_kind: "past", timezone: "UTC", total: items.length, truncated: false, items, ...more };
}

describe("the days, the leagues and the words", () => {
  const labels = (date: number) => sportsDayPills(new Date(2020, 1, date, 23, 30)).map((p) => p.label);

  it("runs from Yesterday through the first Sunday that is not today", () => {
    const start = ["Yesterday", "Today", "Tomorrow"];
    expect(labels(10)).toEqual([...start, "Wed", "Thu", "Fri", "Sat", "Sun"]);
    expect(labels(11)).toEqual([...start, "Thu", "Fri", "Sat", "Sun"]);
    expect(labels(12)).toEqual([...start, "Fri", "Sat", "Sun"]);
    expect(labels(13)).toEqual([...start, "Sat", "Sun"]);
    expect(labels(14)).toEqual([...start, "Sun"]);
    expect(labels(15)).toEqual(start);
    expect(labels(16)).toEqual([...start, "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]);
  });

  it("gives each day its own date across the end of a month and of a year", () => {
    expect(sportsDayPills(new Date(2020, 1, 29, 1)).map((p) => p.day)).toEqual([
      "2020-02-28",
      "2020-02-29",
      "2020-03-01",
    ]);
    expect(sportsDayPills(new Date(2019, 11, 31, 12)).slice(0, 3).map((p) => p.day)).toEqual([
      "2019-12-30",
      "2019-12-31",
      "2020-01-01",
    ]);
  });

  it("closes a day with the ruled line, and never with 'all' when the list was cut short", () => {
    const [yesterday, today, tomorrow, sunday] = sportsDayPills(NOW);
    expect(sportsDayClosingLine(yesterday, 18)).toBe("That's all for Yesterday · 18 finals");
    expect(sportsDayClosingLine(yesterday, 1)).toBe("That's all for Yesterday · 1 final");
    expect(sportsDayClosingLine(today, 6)).toBe("That's all for Today · 6 games");
    expect(sportsDayClosingLine(tomorrow, 0)).toBe("That's all for Tomorrow · 0 games");
    expect(sportsDayClosingLine(sunday, 24)).toBe("That's all for Sunday · 24 games");
    expect(sportsDayClosingLine(sunday, 1)).toBe("That's all for Sunday · 1 game");
    expect(sportsDayClosingLine(sunday, 500, true)).toBeNull();
  });

  it("groups by league, big leagues first and the biggest game first, each game once", () => {
    const other = game(14, "handball_made_up", "Made Up Handball", "A", "B", final(30, 20));
    const leagues = sportsDayLeagues([other, ...YESTERDAY, YESTERDAY[0]]);
    expect(leagues.map((l) => l.title)).toEqual(["NBA", "NHL", "Made Up Handball"]);
    expect(leagues.map((l) => l.games.map((g) => (g.data as { id: number }).id))).toEqual([[13, 12], [11], [14]]);
  });

  it("keeps the iPhone's league order and words", () => {
    const swift = path.resolve(__dirname, "../../../ios/Bain Luck/Bain Luck/Utilities");
    const bands = fs.readFileSync(path.join(swift, "SportsLeagueBands401B.swift"), "utf8");
    const keys = [...bands.matchAll(/"([a-z_]+)": LeagueSpec\(rank: \d+/g)].map((m) => m[1]);
    expect(keys.length).toBeGreaterThan(20);
    const shuffled = [...keys].reverse().map((key, i) => game(100 + i, key, key, "A", "B"));
    const order = sportsDayLeagues(shuffled).map((l) => (l.games[0].data as { sport: string }).sport);
    expect(order).toEqual(keys);

    const row = fs.readFileSync(path.join(swift, "SportsDayRow14515.swift"), "utf8");
    expect(row).toContain(`"${SPORTS_DAY_SEARCH_ROW}"`);
    expect(row).toContain(String.raw`"That's all for \(pill.closingDayName) · \(count) \(noun)"`);
  });
});

describe("midnight", () => {
  it("starts the new day on a page nobody touches", async () => {
    jest.useFakeTimers({ now: new Date(2020, 1, 15, 23, 59) });
    const host = document.createElement("div");
    const root = createRoot(host);
    const labels = () => [...host.querySelectorAll("button")].map((b) => b.textContent);
    try {
      act(() => root.render(<SportsDayRow leaguePills={null}>Today&apos;s page</SportsDayRow>));
      expect(labels()).toEqual(["Yesterday", "Today", "Tomorrow"]);
      act(() => void jest.advanceTimersByTime(59_000));
      expect(labels()).toHaveLength(3);
      act(() => void jest.advanceTimersByTime(1_000));
      expect(labels()).toHaveLength(9);
    } finally {
      act(() => root.unmount());
      jest.useRealTimers();
    }
  });
});

describe("the page", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    // Only the date is held: SWR and React keep their real timers.
    jest.useFakeTimers({
      now: NOW,
      doNotFake: [
        "nextTick",
        "queueMicrotask",
        "setImmediate",
        "clearImmediate",
        "setInterval",
        "clearInterval",
        "setTimeout",
        "clearTimeout",
        "performance",
        "requestAnimationFrame",
        "cancelAnimationFrame",
      ],
    });
    window.history.replaceState(null, "", "/sports");
    mockFetchFeed.mockReset().mockResolvedValue({ items: [TODAY], total: 1, limit: 20, offset: 0, has_more: false });
    mockFetchSportsDay.mockReset().mockResolvedValue(day("2020-02-13", YESTERDAY));
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    jest.useRealTimers();
  });

  async function settle() {
    for (let i = 0; i < 5; i++) await act(async () => void (await new Promise((r) => setTimeout(r, 0))));
  }
  async function open() {
    await act(async () =>
      root.render(
        // `keepPreviousData` is what the site's own provider sets.
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, keepPreviousData: true }}>
          <SportsPage />
        </SWRConfig>,
      ),
    );
    await settle();
  }
  async function press(words: string) {
    const button = [...host.querySelectorAll("button")].find((b) => b.textContent?.startsWith(words));
    if (!button) throw new Error(`no button "${words}"`);
    await act(async () => button.click());
    await settle();
  }
  /** What a reader can see: Today stays in the page, hidden, while another day is up. */
  function seen(): string {
    const copy = host.cloneNode(true) as HTMLElement;
    copy.querySelectorAll("[hidden]").forEach((el) => el.remove());
    return copy.textContent ?? "";
  }
  const chosen = () => host.querySelector("[data-testid='sports-day-row'] [aria-pressed='true']")?.textContent;
  const dayCards = () => host.querySelectorAll("[data-testid='sports-day-games'] [data-testid='sports-card']");

  it("opens on Today, as it was, and asks for no day", async () => {
    await open();
    expect(chosen()).toBe("Today");
    expect(seen()).toContain("Gulls—60%");
    expect(seen()).not.toContain("That's all for");
    expect(mockFetchSportsDay).not.toHaveBeenCalled();
    // The days come before the league pills.
    expect(seen().indexOf("Yesterday")).toBeLessThan(seen().indexOf("NFL"));
  });

  it("draws the three fixed days before the browser has taken over", () => {
    // The server renderer wants an encoder that jsdom does not have.
    Object.assign(globalThis, { TextEncoder: globalThis.TextEncoder ?? NodeTextEncoder });
    const { renderToStaticMarkup } = require("react-dom/server");
    const html = renderToStaticMarkup(<SportsPage />);
    const row = html.slice(html.indexOf('data-testid="sports-day-row"'), html.indexOf("League navigation"));
    expect(row.match(/<button/g)).toHaveLength(3);
    expect(row).not.toContain("1970");
    expect(row).not.toContain("aria-label=\"Yesterday");
  });

  it("asks for Yesterday once and draws its finals, with no market under them", async () => {
    await open();
    await press("Yesterday");
    expect(mockFetchSportsDay.mock.calls).toEqual([["2020-02-13"]]);
    expect(chosen()).toBe("Yesterday");
    expect(dayCards()).toHaveLength(3);
    expect(seen()).toContain("Finals3");
    for (const words of ["Bears99", "Gulls✓101", "Sharks✓97", "Owls88", "Comets✓4"]) expect(seen()).toContain(words);
    expect(seen()).toContain("That's all for Yesterday · 3 finals");
    expect(seen()).toContain(SPORTS_DAY_SEARCH_ROW);
    expect(window.location.search).toBe("?day=2020-02-13");

    await press("Today");
    expect(seen()).toContain("Gulls—60%");
    expect(seen()).not.toContain("That's all for");
    expect(window.location.search).toBe("");
    expect(mockFetchSportsDay).toHaveBeenCalledTimes(1);
  });

  it("opens five leagues, keeps the rest to one line, and loses no game", async () => {
    const sports = ["basketball_nba", "icehockey_nhl", "basketball_ncaab", "soccer_epl", "tennis_made_up", "chess_made_up"];
    const items = sports.map((s, i) => game(30 + i, s, `League ${i}`, `Home ${i}`, `Away ${i}`, final(2, 1)));
    mockFetchSportsDay.mockResolvedValue(day("2020-02-13", [...items, items[2]]));
    await open();
    await press("Yesterday");
    expect(dayCards()).toHaveLength(5);
    expect(seen()).toContain("That's all for Yesterday · 6 finals");
    expect(seen()).toContain("League 5 · 1 game");
    await press("League 5");
    expect(dayCards()).toHaveLength(6);
    const drawn = [...dayCards()].map((c) => c.textContent);
    expect(new Set(drawn).size).toBe(6);
  });

  it("never draws one day's games under another while the next list loads", async () => {
    await open();
    await press("Yesterday");
    mockFetchSportsDay.mockReturnValue(new Promise(() => undefined));
    await press("Tomorrow");
    expect(chosen()).toBe("Tomorrow");
    expect(dayCards()).toHaveLength(0);
    expect(seen()).not.toContain("Bears");
    expect(host.querySelector("[aria-label='Loading games']")).not.toBeNull();
  });

  it("a slow answer never replaces the day chosen after it", async () => {
    let answerYesterday: (value: SportsDayResponse) => void = () => undefined;
    const sunday = [game(41, "americanfootball_nfl", "NFL", "Hill Goats", "Bay Herons", { commence_time: "2020-02-16T18:00:00Z" })];
    mockFetchSportsDay.mockImplementation((iso: string) =>
      iso === "2020-02-13"
        ? new Promise((resolve) => (answerYesterday = resolve))
        : Promise.resolve(day(iso, sunday, { day_kind: "future" })),
    );
    await open();
    await press("Yesterday");
    expect(dayCards()).toHaveLength(0);
    await press("Sun");
    expect(seen()).toContain("That's all for Sunday · 1 game");

    // Yesterday's answer arrives now, after the reader has moved on.
    await act(async () => answerYesterday(day("2020-02-13", YESTERDAY)));
    await settle();
    expect(chosen()).toBe("Sun");
    expect(dayCards()).toHaveLength(1);
    expect(seen()).toContain("That's all for Sunday · 1 game");
    expect(seen()).not.toContain("Bears");

    // It was not lost: going back shows it, under its own day.
    await press("Yesterday");
    expect(seen()).toContain("That's all for Yesterday · 3 finals");
    expect(seen()).not.toContain("Goats");
  });

  it("keeps the chosen date from Saturday to Sunday to Monday", async () => {
    const sundays = (kind: "future" | "past") =>
      day("2020-02-16", [game(41, "americanfootball_nfl", "NFL", "Hill Goats", "Bay Herons", kind === "past" ? final(24, 17) : {})], { day_kind: kind });
    const labels = () => [...host.querySelectorAll("[data-testid='sports-day-row'] button")].map((b) => b.textContent);
    // The page is out of sight overnight and comes back into sight.
    const comeBackAt = async (date: number) => {
      jest.setSystemTime(new Date(2020, 1, date, 9));
      await act(async () => void document.dispatchEvent(new Event("visibilitychange")));
      await settle();
    };

    jest.setSystemTime(new Date(2020, 1, 15, 21));
    mockFetchSportsDay.mockResolvedValue(sundays("future"));
    await open();
    expect(labels()).toEqual(["Yesterday", "Today", "Tomorrow"]);
    await press("Tomorrow");
    expect(seen()).toContain("That's all for Tomorrow · 1 game");

    await comeBackAt(16);
    expect(labels()).toEqual(["Yesterday", "Today", "Tomorrow", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]);
    expect(chosen()).toBe("Today");
    expect(seen()).not.toContain("That's all for");
    expect(mockFetchSportsDay).toHaveBeenCalledTimes(1);

    // On Monday Sunday's games are finals: Saturday's copy of them is not used.
    mockFetchSportsDay.mockReturnValue(new Promise(() => undefined));
    await comeBackAt(17);
    expect(labels()).toEqual(["Yesterday", "Today", "Tomorrow", "Wed", "Thu", "Fri", "Sat", "Sun"]);
    expect(chosen()).toBe("Yesterday");
    expect(dayCards()).toHaveLength(0);
    expect(seen()).not.toContain("That's all for");

    await act(async () => root.unmount());
    mockFetchSportsDay.mockClear().mockResolvedValue(sundays("past"));
    root = createRoot(host);
    await open();
    expect(mockFetchSportsDay.mock.calls).toEqual([["2020-02-16"]]);
    expect(seen()).toContain("Goats✓24");
    expect(seen()).toContain("That's all for Yesterday · 1 final");

    // The last pill of that week is the next Sunday, not the one just played.
    await press("Sun");
    expect(mockFetchSportsDay).toHaveBeenLastCalledWith("2020-02-23");
  });

  it("says a failed read failed, and tries again when asked", async () => {
    mockFetchSportsDay.mockRejectedValueOnce(new Error("made-up failure"));
    await open();
    await press("Yesterday");
    expect(seen()).toContain("Couldn't load games");
    expect(seen()).not.toContain("That's all for");
    expect(seen()).not.toContain("made-up failure");
    await press("Retry");
    expect(dayCards()).toHaveLength(3);
    expect(seen()).not.toContain("Couldn't load games");
  });

  it("does not say 'all' when the server cut the day short", async () => {
    mockFetchSportsDay.mockResolvedValue(day("2020-02-13", YESTERDAY, { truncated: true }));
    await open();
    await press("Yesterday");
    expect(dayCards()).toHaveLength(3);
    expect(seen()).not.toContain("That's all for");
    expect(seen()).toContain(SPORTS_DAY_SEARCH_ROW);
  });

  it("comes back to the day in the address, and to Today when that day is not in the row", async () => {
    window.history.replaceState(null, "", "/sports?day=2020-02-16");
    await open();
    expect(chosen()).toBe("Sun");
    expect(mockFetchSportsDay.mock.calls).toEqual([["2020-02-16"]]);

    await act(async () => root.unmount());
    mockFetchSportsDay.mockClear();
    window.history.replaceState(null, "", "/sports?day=2019-02-16");
    root = createRoot(host);
    await open();
    expect(chosen()).toBe("Today");
    expect(mockFetchSportsDay).not.toHaveBeenCalled();
  });

  it("opens Search from the last row", async () => {
    await open();
    await press("Yesterday");
    expect(host.querySelector("[data-testid='search-overlay']")).toBeNull();
    await press(SPORTS_DAY_SEARCH_ROW);
    expect(host.querySelector("[data-testid='search-overlay']")).not.toBeNull();
  });
});
