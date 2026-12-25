/** @jest-environment jsdom */

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import DiscoverFeedIntro from "@/components/discover/FirstRunOrientation";
import { comparisonId, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

let mockQuery = "";
let mockOwner = true;
jest.mock("@/lib/discover/kitPreview", () => ({
  kitPreview: {
    subscribe: () => () => {},
    isOn: () => mockOwner && mockQuery === "kit=1",
  },
}));
jest.mock("@/lib/firebase", () => ({ getIdTokenAfterAuthReady: async () => "fixture" }));
jest.mock("@/lib/adminFetch", () => ({
  adminFetchJSON: async (path: string) => {
    const response = await fetch(path);
    if (!response.ok) throw new Error("preview unavailable");
    return response.json();
  },
}));
jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(mockQuery),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
}));
jest.mock("@/lib/api", () => ({ API_URL: "" }));

const base = { source: "kalshi", expires_at: "2099-05-01T00:00:00Z", oldest_quote: null } as const;

function revenue(offset: number): Extract<Comparison, { measure: "revenue" }> {
  return {
    ...base, kind: "shared_ladder", measure: "revenue", method: "linear_quartiles",
    period: "q4 2028", axis: [1000, 3000],
    rows: [1, 2, 3].map(i => ({
      name: "Issuer " + (offset + i), market_id: String(offset + i),
      low: 1000, median: 2000, high: 3000,
    })),
  };
}

const podium: Comparison = {
  ...base, source: "polymarket", kind: "podium", title: "Best AI lab this month?",
  market_ids: ["21", "22", "23"],
  rows: ["Fir", "Oak", "Elm", "Pine"].map((name, i) => ({
    name, outcome_ids: [1, 2, 3].map(n => String(n * 10 + i)), probabilities: [.25, .25, .25],
  })),
};

const movies: Comparison = {
  ...base, kind: "shared_ladder", measure: "rotten tomatoes score", method: "peak_quoted_bin",
  axis: [0, 100], period: "2029-01",
  rows: [1, 2, 3].map(i => ({
    name: "Film " + i, market_id: String(30 + i), low: 76, high: 80, band_probability: .41,
  })),
};

let root: Root;
let host: HTMLDivElement;
const originalFetch = global.fetch;
const rollout = process.env.NEXT_PUBLIC_DISCOVER_COMPARISONS;
const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const originalAct = flags.IS_REACT_ACT_ENVIRONMENT;

beforeEach(() => {
  mockOwner = true;
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  delete process.env.NEXT_PUBLIC_DISCOVER_COMPARISONS;
  host = document.createElement("div");
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = originalAct;
  global.fetch = originalFetch;
  if (rollout === undefined) delete process.env.NEXT_PUBLIC_DISCOVER_COMPARISONS;
  else process.env.NEXT_PUBLIC_DISCOVER_COMPARISONS = rollout;
});

async function mount(query: string, cards: Comparison[], ok = true) {
  mockQuery = query;
  global.fetch = jest.fn().mockResolvedValue({ ok, json: async () => ({ cards }) });
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <DiscoverFeedIntro visible={false} />
      </SWRConfig>,
    );
  });
}

it("dates the oldest update in the reader's zone only when the time is known", async () => {
  await mount("kit=1", [
    { ...podium, oldest_quote: "2020-02-03T12:10:00-08:00" },
    movies,
    { ...revenue(40), oldest_quote: "invalid" },
  ]);
  expect(Array.from(host.querySelectorAll("article footer"), el => el.textContent)).toEqual([
    "Oldest update · Feb 3, 8:10 PM UTC",
    "Update time unavailable",
    "Update time unavailable",
  ]);
});

it("makes no default request for the returning reader", async () => {
  await mount("", [podium]);
  expect(global.fetch).not.toHaveBeenCalled();
  expect(host.innerHTML).toBe("");
});

it("keeps the preview closed when the shared Kit check refuses the reader", async () => {
  mockOwner = false;
  await mount("kit=1", [podium]);
  expect(global.fetch).not.toHaveBeenCalled();
  expect(host.innerHTML).toBe("");
});

it("mounts all seven comparisons with separate links for all three placements and both Q4 groups", async () => {
  const first = revenue(0), second = revenue(3);
  expect(comparisonId(first)).not.toEqual(comparisonId(second));
  await mount("kit=1", [
    podium, movies, first, { ...movies, period: "2029-02", rows: movies.rows.map(
      row => ({ ...row, market_id: "1" + row.market_id }),
    ) }, second, revenue(6), revenue(9),
  ]);
  expect(global.fetch).toHaveBeenCalledWith("/api/markets/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1&ranks=1&milestones=1&fields=1&balances=1&dates=1");
  expect(host.querySelectorAll("article")).toHaveLength(7);
  expect(Array.from(host.querySelectorAll("tbody tr:first-child a"), a => a.getAttribute("href")))
    .toEqual(["/futures/21", "/futures/22", "/futures/23"]);
  for (let i = 1; i <= 6; i++) expect(host.querySelectorAll(`a[href="/futures/${i}"]`)).toHaveLength(1);
  expect(host.textContent).toContain("76–80%");
  expect(host.textContent).toContain("41%");
  expect(host.textContent).toContain("January 2029");
  expect(host.textContent).toContain("$1B – $3B");
  expect(host.textContent).toContain("$2B");
});

it("supports a build-time rollout without a query string", async () => {
  process.env.NEXT_PUBLIC_DISCOVER_COMPARISONS = "1";
  await mount("", [podium]);
  expect(global.fetch).toHaveBeenCalledWith("/api/markets/comparisons?kit=1&extended=1&awards=1&seasons=1&football=1&college=1&ranks=1&milestones=1&fields=1&balances=1&dates=1", { credentials: "omit" });
  expect(host.querySelectorAll("article")).toHaveLength(1);
});

it("honors explicit kit=0 after rollout", async () => {
  process.env.NEXT_PUBLIC_DISCOVER_COMPARISONS = "1";
  await mount("kit=0", [podium]);
  expect(global.fetch).not.toHaveBeenCalled();
});

it("leaves no empty rail on failure", async () => {
  await mount("kit=1", [movies], false);
  expect(host.innerHTML).toBe("");
});

it("withholds expired cards even from a cached response", async () => {
  await mount("kit=1", [{ ...podium, expires_at: "2000-01-01T00:00:00Z" }, movies]);
  expect(host.querySelector("table")).toBeNull();
  expect(host.querySelectorAll("article")).toHaveLength(1);
});

it("rounds a half step up even after floating point interpolation in USD millions", async () => {
  const card = revenue(0);
  card.axis = [1000, 51000];
  card.rows[0] = { ...card.rows[0], low: 45674.99999999999, median: 48000, high: 51000 };
  await mount("kit=1", [card]);
  expect(host.textContent).toContain("$45.68B – $51B");
});

it("retires a visible comparison when its first contract closes between price reads", async () => {
  jest.useFakeTimers({ now: new Date("2028-01-01T00:00:00Z") });
  try {
    await mount("kit=1", [
      { ...podium, expires_at: "2028-01-01T00:00:03Z" },
      { ...movies, expires_at: "2028-01-01T00:00:08Z" },
    ]);
    expect(host.querySelectorAll("article")).toHaveLength(2);
    await act(async () => { await jest.advanceTimersByTimeAsync(3_000); });
    expect(host.querySelector("table")).toBeNull();
    expect(host.querySelectorAll("article")).toHaveLength(1);
    await act(async () => { await jest.advanceTimersByTimeAsync(5_000); });
    expect(host.innerHTML).toBe("");
    expect(global.fetch).toHaveBeenCalledTimes(1);
  } finally {
    jest.useRealTimers();
  }
});

it("keeps view estimates out of dollars and each film on its own contract", async () => {
  const views: Comparison = {
    ...base, kind: "shared_ladder", measure: "peak daily youtube views", method: "linear_quartiles",
    period: "january 2030", axis: [1e6, 3e6],
    rows: [1, 2, 3].map(i => ({
      name: "Artist " + i, market_id: String(i), low: 1e6, median: 1.25e6, high: 3e6,
    })),
  };
  const weekend: Comparison = {
    ...base, source: "polymarket", kind: "opening_weekend", period: "2030-01",
    films: ["Moon", "Valley"], market_ids: ["4", "5"],
    rows: [
      { low: 20, high: 30, outcome_ids: ["41", "52"], probabilities: [.15, .46] },
      { low: 30, high: 40, outcome_ids: ["42", "53"], probabilities: [.46, .25] },
    ],
  };
  await mount("kit=1", [views, weekend]);
  const [music, films] = Array.from(host.querySelectorAll("article"));
  expect(music.textContent).toContain("Peak daily YouTube views");
  expect(music.textContent).toContain("January 2030");
  expect(music.textContent).toContain("1.25M");
  expect(music.textContent).not.toMatch(/revenue|\$/i);
  expect(films.textContent).toContain("Shared ranges only");
  expect(films.textContent).toContain("$20M–$30M");
  expect(films.textContent).not.toMatch(/median|middle 50/i);
  expect(comparisonId(weekend)).toBe("polymarket/4/5");
  expect(Array.from(films.querySelectorAll("a"), a => [a.textContent, a.getAttribute("href")])).toEqual([
    ["Moon", "/futures/4"], ["Valley", "/futures/5"],
    ["15%", "/futures/4"], ["46%", "/futures/5"],
    ["46%", "/futures/4"], ["25%", "/futures/5"],
  ]);
});

it("keeps separate award and score contracts when titles coincide", async () => {
  const nominations: Comparison = {
    ...base, kind: "award_count", measure: "oscar_nominations", edition: "",
    year: 2029, threshold: 6, axis: [0, 8],
    rows: movies.rows.map(({ name }, i) => ({
      name, market_id: String(50 + i), outcome_id: String(500 + i),
      low: 4, median: 6, high: 8, probability: .62,
    })),
  };
  await mount("kit=1", [movies, nominations]);
  const [scores, counts] = Array.from(host.querySelectorAll("article"));
  expect(scores.textContent).toContain("Film 1");
  expect(scores.querySelector("a")?.getAttribute("href")).toBe("/futures/31");
  expect(counts.textContent).toContain("Film 1");
  expect(counts.textContent).toContain("Oscar nominations");
  expect(counts.textContent).toContain("Chance of 6+");
  expect(counts.querySelector("a")?.getAttribute("href")).toBe("/futures/50");
  expect(comparisonId(nominations)).toBe("kalshi/50/51/52");
});

it("keeps all three football lines on the correct team link, including tiny chances", async () => {
  const football: Comparison = {
    ...base, kind: "football_wins", year: 2030, thresholds: [9, 10, 11],
    oldest_quote: "2020-02-03T12:10:00-08:00",
    rows: ["Rams", "Chargers", "Rams II"].map((name, i) => ({
      name, city: "Los Angeles", market_id: String(81 + i),
      outcome_ids: [String(90 + i), String(100 + i), String(110 + i)],
      probabilities: [.999, .5, .003],
    })),
  };
  await mount("kit=1", [football, movies]);
  const table = host.querySelector("article table")!;
  expect(table.getAttribute("aria-label")).toContain("reaching each win total");
  expect(Array.from(table.querySelectorAll("thead th"), th => th.textContent))
    .toEqual(["Team", "9+", "10+", "11+"]);
  expect(Array.from(table.querySelectorAll("tbody tr:first-child td"), td => td.textContent))
    .toEqual([">99%", "50%", "<1%"]);
  expect(Array.from(table.querySelectorAll("a"), a => a.getAttribute("href")))
    .toEqual(["/futures/81", "/futures/82", "/futures/83"]);
  expect(Array.from(table.querySelectorAll("img"), img => img.src.split("?img=")[1].split("&")[0]))
    .toEqual(["/i/teamlogos/nfl/500/14.png", "/i/teamlogos/nfl/500/24.png"]);
  expect(comparisonId(football)).toBe("kalshi/81/82/83");
});
