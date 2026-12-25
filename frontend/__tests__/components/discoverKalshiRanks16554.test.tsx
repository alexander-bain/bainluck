/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonDirectory } from "@/components/discover/comparisons/ComparisonDirectory";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const card: Extract<Comparison, { kind: "podium" }> = {
  kind: "podium", source: "kalshi", title: "Example poll",
  rank_type: "top", columns: [5, 10, 25],
  expires_at: "2030-02-01T00:00:00Z", oldest_quote: null,
  market_ids: ["75", "30", "42"], field_highs: [null, .5, .85],
  rows: ["Fir", "Ash", "Pine", "Elm"].map((name, i) => ({
    name, outcome_ids: [1, 2, 3].map(n => String(10 * n + i)),
    probabilities: [[.4, .45, .5], [.3, .4, .85], [.2, .5, .6], [.15, .29, .55]][i],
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
  expect(host.querySelector('[aria-sort="descending"] a')?.getAttribute("href"))
    .toBe("/futures/" + card.market_ids[column]);
}

const columns = () => Array.from(host.querySelectorAll("thead th a"), a => a.textContent?.trim());
const order = () => Array.from(host.querySelectorAll("tbody th"), th => th.textContent);

it("sorts cumulative chances without changing the parent of any cell", () => {
  act(() => root.render(<ComparisonCard card={card} />));
  expect(columns()).toEqual(["Top 5", "Top 10", "Top 25"]);
  expect(host.querySelector("table")?.getAttribute("aria-label")).toContain("cutoff");
  expect(host.querySelector('tbody td:first-of-type a[aria-label*="highest chance"]')).toBeNull();
  sort(2);
  expect(order()).toEqual(["Ash", "Pine", "Elm", "Fir"]);
  expect(host.querySelector('tbody a[aria-label="Ash, Top 25, 85%, highest chance"]')
    ?.getAttribute("href")).toBe("/futures/42");
  sort(1);
  expect(order()[0]).toBe("Pine");
  expect(Array.from(host.querySelectorAll("tbody tr:first-child a"), a => a.getAttribute("href")))
    .toEqual(["/futures/75", "/futures/30", "/futures/42"]);
  sort(0);
  expect(order()[0]).toBe("Fir");
});

it("uses the actual second cutoff when there is no Top 10 contract", () => {
  const pair = { ...card, rank_type: "top" as const, columns: [5, 25] as [5, 25],
    market_ids: ["75", "42"], field_highs: [null, .85], rows: card.rows.map(r => ({ ...r,
      outcome_ids: [r.outcome_ids[0], r.outcome_ids[2]],
      probabilities: [r.probabilities[0], r.probabilities[2]],
    })) };
  act(() => root.render(<ComparisonCard card={pair} />));
  expect(host.textContent).not.toContain("Top 10");
  expect(columns()).toEqual(["Top 5", "Top 25"]);
  expect(host.querySelector("thead th:last-child a")?.getAttribute("href")).toBe("/futures/42");
});

it("names team selections separately from individual places", () => {
  const teams = { ...card, rank_type: "team" as const, columns: [1, 2, 3] };
  act(() => root.render(<ComparisonCard card={teams} />));
  expect(host.textContent).not.toContain("#1");
  expect(columns()).toEqual(["1st team", "2nd team", "3rd team"]);
  expect(host.querySelector("select")?.textContent).toContain("Sort by 2nd team chance");
  act(() => root.render(<ComparisonCard card={{ ...teams, rank_type: "place" }} />));
  expect(columns()).toEqual(["#1", "#2", "#3"]);
});

it("finds the visible section and actual cutoffs without joining names across rows", () => {
  const teams = { ...card, title: "Example selections", rank_type: "team" as const,
    market_ids: ["81", "82", "83"], columns: [1, 2, 3] };
  const choose = jest.fn();
  act(() => root.render(<ComparisonDirectory cards={[teams, card]} start={1} end={1}
    onChoose={choose} onClose={jest.fn()} />));
  const input = host.querySelector("input")!;
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  function find(value: string) {
    act(() => {
      set.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    return Array.from(host.querySelectorAll("li button"), b => b.textContent);
  }
  expect(find("Rank cutoffs")).toEqual([expect.stringContaining("Example poll")]);
  expect(find("Team selections")).toEqual([expect.stringContaining("Example selections")]);
  expect(find("Top 15")).toEqual([]);
  expect(find("rank cutoffs Fir Pine")).toEqual([]);
  expect(find("Top 25 Ash")).toEqual([expect.stringContaining("Ash")]);
  act(() => host.querySelector<HTMLButtonElement>("li button")!.click());
  expect(choose).toHaveBeenCalledWith(1);
});
