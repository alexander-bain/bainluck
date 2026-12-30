/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const card: Extract<Comparison, { kind: "opening_weekend" }> = {
  kind: "opening_weekend", source: "polymarket", period: "2030-01",
  expires_at: new Date(Date.now() + 60000).toISOString(), oldest_quote: null,
  market_ids: ["11", "12"], films: ["River", "Orchard"],
  rows: [
    { low: 10, high: 15, outcome_ids: ["1", "2"], probabilities: [.34, .05] },
    { low: 15, high: 20, outcome_ids: ["3", "4"], probabilities: [.34, .22] },
    { low: 20, high: 25, outcome_ids: ["5", "6"], probabilities: [.01, 0] },
  ],
};

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const initial = flags.IS_REACT_ACT_ENVIRONMENT;
const host = document.createElement("div");
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = initial;
});

it("pairs the original chances around each shared range without rescaling", () => {
  act(() => root.render(<ComparisonCard card={card} />));
  const table = host.querySelector("table")!;
  expect(Array.from(table.querySelectorAll("thead th"), th => th.textContent))
    .toEqual(["River", "US dollars", "Orchard"]);
  expect(Array.from(table.querySelectorAll("thead a"), a => a.getAttribute("href")))
    .toEqual(["/futures/11", "/futures/12"]);
  Array.from(table.tBodies[0].rows).forEach((row, i) => {
    const label = ["$10M–$15M", "$15M–$20M", "$20M–$25M"][i];
    expect(row.cells[1].scope).toBe("row");
    expect(row.cells[1].textContent).toBe(label);
    [0, 2].forEach((cell, col) => {
      const link = row.cells[cell].querySelector("a")!;
      expect(link.getAttribute("href")).toBe("/futures/" + card.market_ids[col]);
      expect(link.getAttribute("aria-label")).toContain(card.films[col] + ", " + label);
      const fill = link.querySelector<HTMLElement>('[aria-hidden="true"] > span')!;
      expect(parseFloat(fill.style.width)).toBeCloseTo(card.rows[i].probabilities[col] * 100);
    });
  });
});

it("marks all positive ties per film and limits the claim to the displayed ranges", () => {
  act(() => root.render(<ComparisonCard card={card} />));
  expect(host.querySelector("caption")!.textContent).toContain("among the ranges shown");
  const peaks = host.querySelectorAll('td a[aria-label*="highest chance shown"]');
  expect(Array.from(peaks, a => a.textContent)).toEqual(["34%", "34%", "22%"]);
});

it("never calls zero a high", () => {
  const rows = card.rows.map(row => ({ ...row, probabilities: [0, 0] }));
  act(() => root.render(<ComparisonCard card={{ ...card, rows }} />));
  expect(host.querySelector('caption, td a[aria-label*="highest"]')).toBeNull();
});
