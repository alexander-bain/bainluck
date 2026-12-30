/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonDirectory } from "@/components/discover/comparisons/ComparisonDirectory";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const card: Extract<Comparison, { kind: "milestones" }> = {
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

it.each([true, false])("keeps every market attached through sorting, by subject %s", bySubject => {
  const table = bySubject ? card : { ...card, section: "Playoffs", title: "Cup", subject: "Club",
    columns: ["Quarters", "Semis", "Final"], by_subject: false, market_ids: ["88", "77", "99"] };
  act(() => root.render(<ComparisonCard card={table} />));
  expect(host.querySelectorAll("thead a")).toHaveLength(bySubject ? 0 : 3);
  expect(host.textContent).not.toContain("#1");
  for (const i of [2, 1, 0]) {
    sort(i);
    const header = host.querySelector("[aria-sort]")!;
    expect(header.textContent?.trim()).toBe(table.columns[i]);
    if (!bySubject) expect(header.querySelector("a")?.getAttribute("href")).toBe("/futures/" + table.market_ids[i]);
    const expected = [...table.rows].sort((a, b) => b.probabilities[i] - a.probabilities[i]);
    const rows = host.querySelectorAll("tbody tr");
    expect(rows).toHaveLength(4);
    rows.forEach((row, n) => {
      const subject = expected[n];
      expect(row.querySelector("th")?.textContent).toBe(subject.name);
      row.querySelectorAll("td a").forEach((a, j) => {
        const index = bySubject ? table.rows.indexOf(subject) : j;
        expect(a.getAttribute("href")).toBe("/futures/" + table.market_ids[index]);
        expect(a.getAttribute("aria-label")).toContain(subject.name + ", " + table.columns[j]);
        expect(a.textContent).toBe(Math.round(subject.probabilities[j] * 100) + "%");
        expect(a.getAttribute("aria-label")?.includes("highest chance shown")).toBe(table.rows.indexOf(subject) === j);
      });
    });
  }
});

it("finds a real column label and a subject together", () => {
  const choose = jest.fn();
  act(() => root.render(<ComparisonDirectory cards={[card]} start={1} end={1}
    onChoose={choose} onClose={jest.fn()} />));
  const input = host.querySelector("input")!;
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  act(() => {
    set.call(input, "awards 3+ ash");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(host.querySelector("li button")?.textContent).toContain("Ash");
  act(() => host.querySelector<HTMLButtonElement>("li button")!.click());
  expect(choose).toHaveBeenCalledWith(0);
});

it("does not promote a visible runner-up when the highest chance is missing", () => {
  act(() => root.render(<ComparisonCard card={{ ...card, field_highs: [.9, null, .6] }} />));
  sort(1);
  expect(host.querySelector("caption")?.textContent).toContain("outside this table");
  expect(host.querySelectorAll('a[aria-label*="highest chance"]')).toHaveLength(2);
  expect(host.querySelectorAll('td:nth-child(3) a[aria-label*="highest chance"]')).toHaveLength(0);
});

it("explains the highlight when two different chances round to the same percentage", () => {
  const rows = card.rows.map((row, i) => i === 1 ? { ...row, probabilities: [.899, .7, .55] } : row);
  act(() => root.render(<ComparisonCard card={{ ...card, rows }} />));
  expect(host.querySelector("caption")?.textContent).toContain("before rounding");
  const first = host.querySelectorAll("td:nth-child(2) a");
  expect(first[0].textContent).toBe(first[1].textContent);
  expect(first[0].getAttribute("aria-label")).toContain("highest chance");
  expect(first[1].getAttribute("aria-label")).not.toContain("highest chance");
});
