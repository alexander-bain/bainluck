/** @jest-environment jsdom */

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { ComparisonCard, comparisonId } from "@/components/discover/comparisons/ComparisonCard";
import type { SeasonTotal } from "@/components/discover/comparisons/SeasonTotalsCard";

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
let root: Root;

beforeEach(() => {
  jest.useFakeTimers({ now: new Date("2030-01-03T12:00:00Z") });
});

afterEach(() => {
  act(() => root.unmount());
  jest.useRealTimers();
  flags.IS_REACT_ACT_ENVIRONMENT = originalAct;
});

function render(card: SeasonTotal) {
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.createElement("div");
  root = createRoot(host);
  act(() => root.render(<ComparisonCard card={card} />));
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
