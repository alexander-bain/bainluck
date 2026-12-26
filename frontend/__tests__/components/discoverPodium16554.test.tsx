/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const labMark = "https://thumb.wikimedia.org/wikipedia/commons/thumb/sample.png";
const card: Extract<Comparison, { kind: "podium" }> = {
  kind: "podium", source: "polymarket", title: "Lab rankings",
  expires_at: "2019-04-03T00:00:00Z", oldest_quote: null,
  market_ids: ["1", "2", "3"], field_highs: [.4, .7, .3],
  rows: ["Red", "Blue", "Rose", "Pink"].map((name, i) => ({
    name, outcome_ids: [1, 2, 3].map(n => String(10 * n + i)),
    probabilities: [[.4, .1, .3], [.2, .1, .3], [.15, .05, .2], [.1, .05, .1]][i],
    logo_url: i === 0 ? labMark : "https://thumb.wikimedia.org.example.org/image",
  })),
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

it("shows an off-table high without promoting a displayed runner-up and keeps genuine ties", () => {
  act(() => root.render(<ComparisonCard card={card} />));
  expect(host.querySelector("caption")?.textContent).toContain("#2 at 70%");
  expect(Array.from(host.querySelectorAll("a.leader"), a => a.getAttribute("href")))
    .toEqual(["/futures/1", "/futures/3", "/futures/3"]);
  expect(host.querySelectorAll("a[aria-label*='highest chance']")).toHaveLength(3);
  expect(host.querySelectorAll("a[href='/futures/2']")).toHaveLength(5);
  expect(host.querySelector<HTMLElement>(".scale span")?.style.width).toBe("40%");
});

it("keeps older responses readable without claiming a leader or inventing an image", () => {
  act(() => root.render(<ComparisonCard card={{ ...card, field_highs: undefined }} />));
  expect(host.querySelector(".leader, caption")).toBeNull();
  expect(host.querySelectorAll("tbody a")).toHaveLength(12);
  expect(host.querySelectorAll("img")).toHaveLength(1);
  const img = host.querySelector("img")!;
  act(() => { img.dispatchEvent(new Event("error")); });
  expect(img.hidden).toBe(true);
  expect(host.querySelector("tbody th")?.textContent).toBe("Red");
});
