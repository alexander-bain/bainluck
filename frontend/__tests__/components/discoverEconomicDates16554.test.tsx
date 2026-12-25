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

it.each([
  ["Monthly inflation", "Month", "previous month"],
  ["Treasury yields", "Date", "yield exceeds"],
  ["Exchange rates", "Date", "one euro"],
])("orders %s by date and keeps all three prices linked to their own date", (section, subject, wording) => {
  const table: Table = {
    kind: "milestones", source: "kalshi", title: "Market dates", subject, section,
    columns: ["Above 1", "Above 2", "Above 3"], by_subject: true, field_highs: [.85, .7, .37],
    expires_at: "2030-03-01T00:00:00Z", oldest_quote: null,
    market_ids: ["99", "35", "28", "1"],
    rows: ["Jan", "Feb", "Mar", "Apr"].map((name, i) => ({
      name, outcome_ids: [1, 2, 3].map(n => String(10 * n + i)),
      probabilities: [[.62, .55, .21], [.85, .55, .32], [.8, .7, .25], [.68, .5, .37]][i],
    })),
  };
  act(() => root.render(<ComparisonCard card={table} />));
  expect(host.textContent).toContain(wording);
  expect(host.querySelector('[aria-sort="ascending"]')!.textContent).toBe(subject);
  for (const index of [0, 1, 2, -1]) {
    sort(index);
    const rows = Array.from(host.querySelectorAll("tbody tr"));
    expect(rows[0].querySelector("th")!.textContent).toBe(table.rows[index + 1].name);
    for (const row of rows) {
      const i = table.rows.findIndex(r => r.name === row.querySelector("th")!.textContent);
      const links = Array.from(row.querySelectorAll("a"));
      expect(links).toHaveLength(3);
      links.forEach((a, j) => {
        expect(a.getAttribute("href")).toBe("/futures/" + table.market_ids[i]);
        expect(a.getAttribute("aria-label")).toContain(table.columns[j]);
        expect(a.textContent).toBe(Math.round(table.rows[i].probabilities[j] * 100) + "%");
      });
    }
  }
});
