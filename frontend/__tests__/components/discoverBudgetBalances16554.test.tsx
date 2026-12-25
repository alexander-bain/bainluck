/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

type Table = Extract<Comparison, { kind: "shared_ladder" }>;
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

const card: Table = {
  kind: "shared_ladder", measure: "government budget balance", method: "linear_quartiles",
  period: "2029", axis: [-10, 0], source: "kalshi", oldest_quote: null,
  expires_at: "2030-04-20T12:59:00Z",
  rows: [
    { name: "Japan", market_id: "11", low: -3, median: -2, high: -1 },
    { name: "Germany", market_id: "14", low: -7, median: -5.25, high: -4 },
    { name: "US", market_id: "18", low: -10, median: -9, high: -8 },
  ],
};

it("keeps the sign, denominator and country links on one axis with zero at the right", () => {
  act(() => root.render(<ComparisonCard card={card} />));
  expect(host.textContent).toContain("2029 estimates as a share of GDP");
  expect(host.textContent).toContain("deficit");
  expect(host.textContent).not.toMatch(/Dollars|Views|revenue|\$/i);
  expect(host.querySelector("button")).toBeNull();
  const links = Array.from(host.querySelectorAll("li a"));
  expect(links.map(a => a.getAttribute("href"))).toEqual(["/futures/11", "/futures/14", "/futures/18"]);
  expect(links[1].textContent).toContain("−7% to −4%");
  expect(links[1].querySelector("strong")!.textContent).toBe("−5.25%");
  expect(links[0].querySelector<HTMLElement>(".dot")!.style.left).toBe("80%");
  expect(links[2].querySelector<HTMLElement>(".dot")!.style.left).toBe("10%");
  expect(host.querySelector(".axis")!.textContent).toBe("−10%−5%0%");
  expect(host.textContent).not.toContain("−0.00%");
});
