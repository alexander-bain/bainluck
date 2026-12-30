/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

type Table = Extract<Comparison, { kind: "milestones" }>;
const card: Table = {
  kind: "milestones", source: "kalshi", title: "Example awards", subject: "Artist",
  section: "Award wins", columns: ["2+", "3+", "4+"], by_subject: true, field_highs: [.9, .7, .6],
  expires_at: "2030-02-01T00:00:00Z", oldest_quote: null,
  market_ids: ["75", "30", "42", "36"],
  rows: ["Fir", "Ash", "Pine", "Elm"].map((name, i) => ({
    name, outcome_ids: [1, 2, 3].map(n => String(10 * n + i)),
    probabilities: [[.9, .45, .35], [.85, .7, .55], [.7, .6, .6], [.65, .29, .15]][i],
  })),
};

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const initial = flags.IS_REACT_ACT_ENVIRONMENT;
const host = document.createElement("div");
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  jest.useFakeTimers({ now: Date.UTC(2030, 0, 1) });
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = initial;
  jest.useRealTimers();
});

function sort(column: number) {
  const select = host.querySelector("select")!;
  act(() => {
    select.value = String(column);
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(host.querySelectorAll("[aria-sort]")).toHaveLength(1);
}

const homes: Table = {
  ...card, title: "NBA home playoff games · 2030", subject: "Team", section: "Playoffs",
  columns: ["4+", "6+", "8+"],
  rows: ["New York", "LA Lakers", "Miami", "Boston"].map((name, i) => ({
    ...card.rows[i], name, mark: { kind: "nba", detail: i === 1 ? "Los Angeles L" : name },
  })),
};

function show(table: Table) {
  act(() => root.render(<ComparisonCard card={table} />));
  return Array.from(host.querySelectorAll("tbody tr"));
}

it("keeps each club, crest and destination together when sorted and on image failure", () => {
  const rows = show(homes);
  const lakers = rows[1].querySelector("img")!;
  expect(lakers.getAttribute("alt")).toBe("");
  expect(new Set(rows.map(r => r.querySelector("img")!.src)).size).toBe(4);
  sort(1);
  const top = host.querySelector("tbody tr")!;
  expect(top.querySelector("img")).toBe(lakers);
  act(() => { lakers.dispatchEvent(new Event("error")); });
  expect(lakers.hidden).toBe(true);
  expect(top.querySelector("th")!.textContent).toBe("LA Lakers");
  expect(Array.from(top.querySelectorAll("a"), a => a.getAttribute("href"))).toEqual(Array(3).fill("/futures/30"));
});

it("does not put NBA crests on shared WNBA cities or mismatched teams", () => {
  show({ ...homes, title: "WNBA postseason · 2030", by_subject: false });
  expect(host.querySelector("img")).toBeNull();
  const rows = show({ ...homes, rows: homes.rows.map(row => ({ ...row, name: "Los Angeles" })) });
  expect(rows[1].querySelector("img")).toBeNull();
});

it("requires the film ceremony, release year and poster host", () => {
  const film = { ...card, title: "35th Critics Choice Awards · 2030", subject: "Film" };
  const table: Table = { ...film, rows: film.rows.map((row, i) => ({
    ...row, mark: { kind: "tmdb_poster", detail: i === 1 ? "2030" : "2029",
      url: i === 2 ? "https://image.tmdb.org.invalid/img.jpg" : "https://image.tmdb.org/t/p/w342/test" + i + ".jpg" },
  })) };
  expect(show(table).map(r => !!r.querySelector("img"))).toEqual([true, false, false, true]);
  expect(host.textContent).toContain("Posters by TMDB");
  show({ ...table, subject: "Artist" });
  expect(host.querySelector("img")).toBeNull();
});

it("limits player and club images to the expected ESPN paths and venue", () => {
  const players: Table = { ...card, by_subject: false, subject: "Player", rows: card.rows.map((row, i) => ({
    ...row, mark: { kind: "portrait", url: [
      "https://a.espncdn.com/i/headshots/nhl/players/full/123.png",
      "https://a.espncdn.com.invalid/i/headshots/nhl/players/full/123.png",
      "https://a.espncdn.com/i/headshots/nba/players/full/123.png?redirect=1",
      "https://a.espncdn.com/i/teamlogos/soccer/500/359.png",
    ][i] },
  })) };
  show(players);
  expect(host.querySelectorAll("img")).toHaveLength(1);
  show({ ...players, source: "polymarket" });
  expect(host.querySelector("img")).toBeNull();
});
