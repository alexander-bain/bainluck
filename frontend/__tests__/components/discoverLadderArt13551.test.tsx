/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const url = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a1/example.svg/330px-example.svg.png";
const rows = ["Maple Works", "Blue Bay", "Little River"].map((name, i) => ({
  name, market_id: String(i + 1), low: 20, median: 30, high: 40,
  logo_url: [url, url.replace(".org/", ".org.example/"), undefined][i],
}));
const card: Extract<Comparison, { measure: "revenue" }> = {
  kind: "shared_ladder", source: "kalshi", measure: "revenue", method: "linear_quartiles",
  expires_at: new Date(Date.now() + 60000).toISOString(), oldest_quote: null,
  axis: [0, 60], period: "q1 2030", rows,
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

function show(data: Comparison) {
  act(() => root.render(<ComparisonCard card={data} />));
}

it("keeps a usable name, median and destination if the mark fails", () => {
  show(card);
  expect(host.querySelectorAll("img")).toHaveLength(1);
  const img = host.querySelector("img")!;
  expect(img.getAttribute("src")).toBe(url);
  expect(img.alt).toBe("");
  expect(img.closest("a")?.getAttribute("href")).toBe("/futures/1");
  const copy = host.textContent;
  act(() => { img.dispatchEvent(new Event("error")); });
  expect(host.querySelector("img")).toBeNull();
  expect(host.textContent).toBe(copy);
  show(card);
  expect(host.querySelector("img")).toBeNull();
  expect(host.querySelectorAll("li strong")).toHaveLength(3);
  expect(host.querySelector("li a")?.textContent).toContain("Maple Works");
  expect(host.querySelector("li a")?.getAttribute("href")).toBe("/futures/1");
});

it("does not lend the mark to another venue or to a view count", () => {
  show({ ...card, source: "polymarket" });
  expect(host.querySelector("img")).toBeNull();
  show({ ...card, measure: "peak daily youtube views", period: "March 2030" });
  expect(host.querySelector("img")).toBeNull();
});

it("clears the mark when the server stops supplying it", () => {
  show(card);
  expect(host.querySelector("img")).not.toBeNull();
  show({ ...card, rows: rows.map(row => ({ ...row, logo_url: undefined })) });
  expect(host.querySelector("img")).toBeNull();
});
