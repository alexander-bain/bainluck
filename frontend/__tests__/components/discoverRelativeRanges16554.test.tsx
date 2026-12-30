/** @jest-environment jsdom */

import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
}));

const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const previous = flags.IS_REACT_ACT_ENVIRONMENT;
let root: Root;
let host: HTMLElement;

beforeEach(() => {
  jest.useFakeTimers({ now: Date.UTC(2030, 0, 5) });
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  flags.IS_REACT_ACT_ENVIRONMENT = previous;
  jest.useRealTimers();
});

const revenue = {
  kind: "shared_ladder", measure: "revenue", source: "kalshi", method: "linear_quartiles",
  axis: [0, 12000], period: "Q1 2030", oldest_quote: null, expires_at: "2030-04-01",
  rows: [
    { name: "Sun", market_id: "1", low: 8000, median: 10000, high: 11000 },
    { name: "Dusk", market_id: "2", low: 950, median: 1000, high: 1150 },
    { name: "Sky", market_id: "3", low: 490, median: 500, high: 525 },
  ],
} satisfies Comparison;

const inputs = () => host.querySelectorAll("input");
const links = () => [...host.querySelectorAll("a")].map(a => a.getAttribute("href"));

it("uses a common ±20% axis, with asymmetric bands, unchanged medians and links", () => {
  act(() => root.render(<ComparisonCard card={revenue} />));
  const original = host.textContent;
  expect(original).toContain("$8B – $11B");
  expect(inputs()[0].checked).toBe(true);
  const urls = links();
  act(() => inputs()[1].click());
  expect(host.textContent).toContain("−20% to +10%$10B");
  expect(host.textContent).toContain("−5% to +15%$1B");
  expect(host.textContent).toContain("−20%0%+20%");
  const bands = host.querySelectorAll<HTMLElement>("li [aria-hidden] span[style]");
  expect([...bands].map(b => b.style.left)).toEqual(["0%", "50%", "37.5%", "50%", "45%", "50%"]);
  expect(bands[2].style.right).toBe("12.5%");
  expect(links()).toEqual(urls);
  act(() => inputs()[0].click());
  expect(host.textContent).toBe(original);
});

it("keeps the scale local to one card and recalculates it on refresh", () => {
  const render = (high: number) => act(() => root.render(<>
    <ComparisonCard card={revenue} />
    <ComparisonCard card={{ ...revenue, measure: "peak daily youtube views",
      axis: [0, 2000000], rows: revenue.rows.map((row, i) => ({
        ...row, market_id: String(i + 4), low: 999800, median: 1000000, high,
      })) }} />
  </>));
  render(1004100);
  act(() => inputs()[3].click());
  expect(inputs()[0].checked).toBe(true);
  expect(inputs()[2].name).not.toBe(inputs()[0].name);
  expect(host.textContent).toContain("−0.02% to +0.41%1M");
  expect(host.textContent).toContain("−0.5%0%+0.5%");
  render(1006400);
  expect(host.textContent).toContain("−0.7%0%+0.7%");
  expect(host.textContent).toContain("$8B – $11B");
});

it.each([0, 8000, 11001, NaN, Infinity])("omits the option for an invalid median %s", median => {
  const rows = revenue.rows.map((row, i) => i ? row : { ...row, median });
  act(() => root.render(<ComparisonCard card={{ ...revenue, rows }} />));
  expect(inputs()).toHaveLength(0);
});

it("keeps quoted movie bins in score units", () => {
  act(() => root.render(<ComparisonCard card={{ ...revenue, measure: "rotten tomatoes score",
    method: "peak_quoted_bin", axis: [0, 100], period: "2030-01",
    rows: revenue.rows.map(({ name, market_id }) => ({ name, market_id, low: 70, high: 79, band_probability: .3 })),
  }} />));
  expect(inputs()).toHaveLength(0);
  expect(host.textContent).toContain("70–79%");
});
