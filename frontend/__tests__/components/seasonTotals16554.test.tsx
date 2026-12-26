/** @jest-environment jsdom */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { ComparisonCard, comparisonId } from "@/components/discover/comparisons/ComparisonCard";
import type { SeasonTotal } from "@/components/discover/comparisons/SeasonTotalsCard";
import { seasonClub } from "@/components/discover/comparisons/seasonClubs";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

function fixture(nba: boolean): SeasonTotal {
  const threshold = nba ? 50 : 100;
  return {
    kind: "season_total", source: "kalshi", year: 2030, expires_at: "2030-04-01T00:00:00Z",
    oldest_quote: null, measure: nba ? "nba_wins" : "nhl_points",
    threshold, axis: [threshold - 10, threshold + 10],
    rows: ["North", "East", "West"].map((name, i) => ({
      name, market_id: String(10 + i), outcome_id: String(100 + i),
      probability: [.998, .50, .003][i], band_probability: .31,
      low: threshold - i * 5, high: threshold - i * 5 + 4,
      band_outcome_ids: [String(200 + i), String(300 + i)],
    })),
  };
}

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const originalAct = flags.IS_REACT_ACT_ENVIRONMENT;
let root: Root | undefined;

beforeEach(() => {
  jest.useFakeTimers({ now: new Date("2030-01-03T12:00:00Z") });
});

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  jest.useRealTimers();
  flags.IS_REACT_ACT_ENVIRONMENT = originalAct;
});

function render(card: SeasonTotal) {
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  root = createRoot(host);
  act(() => root?.render(<ComparisonCard card={card} />));
  return host;
}

it("distinguishes range odds from the quoted 50+ chance and links each team", () => {
  const card = fixture(true);
  const el = render(card);
  expect(comparisonId(card)).toBe("kalshi/10/11/12");
  expect(el.querySelector("h3")?.textContent).toBe("NBA win totals");
  expect(el.textContent).toContain("2029–30 season");
  expect(el.textContent).toContain("Update time unavailable");
  expect(el.textContent).toContain("Chance of 50+");
  expect(el.textContent).toContain("45–49 wins · 31%");
  expect(Array.from(el.querySelectorAll("a"), a => a.getAttribute("href"))).toEqual([
    "/futures/10", "/futures/11", "/futures/12",
  ]);
  expect(Array.from(el.querySelectorAll("strong"), n => n.textContent)).toEqual([">99%", "50%", "<1%"]);
  expect(el.querySelector("li:nth-child(2) a")?.getAttribute("aria-label"))
    .toBe("East, 31% chance of 45 to 49 wins, 50% chance of 50 or more wins");
  const bands = el.querySelectorAll<HTMLElement>(".band");
  expect(Array.from(bands, n => [n.style.left, n.style.right]))
    .toEqual([["50%", "25%"], ["25%", "50%"], ["0%", "75%"]]);
  expect(Array.from(el.querySelectorAll<HTMLElement>(".dot"), n => n.style.left))
    .toEqual(["50%", "50%", "50%"]);
});

it("uses hockey units and keeps the common target marked on a wide scale", () => {
  const el = render({ ...fixture(false), axis: [60, 135], oldest_quote: "2030-01-02T10:00:00Z" });
  expect(el.querySelector("h3")?.textContent).toBe("NHL point totals");
  expect(el.textContent).toContain("Oldest update");
  expect(el.textContent).toContain("95–99 points · 31%");
  expect(el.querySelector(".ticks b")?.textContent).toBe("100+");
  expect(el.querySelectorAll(".ticks span").length).toBeLessThanOrEqual(7);
  expect(el.textContent).not.toContain("wins");
});

it.each([
  ["nba_wins", "Los Angeles L", "Los Angeles Lakers", "nba/500/13.png"],
  ["nba_wins", "Los Angeles C", "Los Angeles Clippers", "nba/500/12.png"],
  ["nba_wins", "Boston", "Boston Celtics", "nba/500/2.png"],
  ["nhl_points", "Bruins", "Boston Bruins", "nhl/500/1.png"],
  ["nhl_points", "Sabres", "Buffalo Sabres", "nhl/500/2.png"],
  ["nhl_points", "Mammoth", "Utah Mammoth", "nhl/500/129764.png"],
] as const)("resolves the exact %s label %s", (measure, label, name, path) => {
  const club = seasonClub(measure, label);
  expect(club?.name).toBe(name);
  expect(club?.logo).toContain("/i/teamlogos/" + path);
  expect(seasonClub(measure === "nba_wins" ? "nhl_points" : "nba_wins", label)).toBeNull();
});

it("leaves ambiguous, near and unknown names unillustrated", () => {
  for (const label of ["Los Angeles", "Los Angeles LC", "Boston Jr.", "Sabres B", "constructor"]) {
    expect(seasonClub("nba_wins", label)).toBeNull();
    expect(seasonClub("nhl_points", label)).toBeNull();
  }
  expect(render(fixture(true)).querySelector("img")).toBeNull();
});

it("keeps the team, odds and link available after a crest fails", () => {
  const card = fixture(true);
  card.rows[0].name = "Philadelphia";
  const el = render(card);
  const link = el.querySelector("a")!;
  const img = link.querySelector("img")!;
  expect(img.src).toContain("/i/teamlogos/nba/500/20.png");
  expect(img.alt).toBe("");
  expect(el.querySelectorAll("img")).toHaveLength(1);
  act(() => { img.dispatchEvent(new Event("error")); });
  expect(img.hidden).toBe(true);
  expect(link.textContent).toContain("Philadelphia 76ers");
  expect(link.getAttribute("aria-label")).toContain("Philadelphia 76ers, 31% chance");
  expect(link.getAttribute("href")).toBe("/futures/10");
  expect(link.querySelector("strong")?.textContent).toBe(">99%");
});
