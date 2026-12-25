/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

type Table = Extract<Comparison, { kind: "milestones" }>;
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

const table: Table = {
  kind: "milestones", source: "kalshi", title: "New Year’s Eve · 2030", subject: "City",
  section: "Weather", columns: ["Snow", "Rain"], by_subject: false, field_highs: [.75, .8],
  expires_at: "2030-02-01T00:00:00Z", oldest_quote: null,
  market_ids: ["78", "45"],
  rows: ["Fir", "Ash", "Pine", "Elm"].map((name, i) => ({
    name, outcome_ids: [1, 2].map(n => String(10 * n + i)),
    probabilities: [[.75, .55], [.7, .8], [.65, .5], [.55, .65]][i],
  })),
};

it("keeps each city's two separate weather markets together when rain is sorted first", () => {
  act(() => root.render(<ComparisonCard card={table} />));
  expect(host.textContent).toContain("Both can happen");
  expect(host.querySelector("caption")!.textContent).toContain("cities");
  sort(1);
  const top = host.querySelector("tbody tr")!;
  expect(top.querySelector("th")!.textContent).toBe("Ash");
  const links = Array.from(top.querySelectorAll("a"));
  expect(links.map(a => a.getAttribute("href"))).toEqual(["/futures/78", "/futures/45"]);
  expect(links.map(a => a.textContent)).toEqual(["70%", "80%"]);
});

it.each([
  ["Season honors", "Players can earn both"],
  ["Rookie honors", "A rookie can earn both"],
  ["League phase", "Others can qualify through a playoff"],
  ["Postseason", "reach the conference final"],
  ["Assignments", "They can serve together"],
])("explains the relationship for %s", (section, copy) => {
  act(() => root.render(<ComparisonCard card={{ ...table, section }} />));
  expect(host.textContent).toContain(copy);
});
