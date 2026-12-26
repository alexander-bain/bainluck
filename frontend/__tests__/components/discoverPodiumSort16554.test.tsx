/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import { ComparisonCard, type Comparison } from "@/components/discover/comparisons/ComparisonCard";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ prefetch: _, ...props }: React.ComponentProps<"a"> & { prefetch: boolean }) => <a {...props} />,
}));

const card: Extract<Comparison, { kind: "podium" }> = {
  kind: "podium", source: "polymarket", title: "Weekly songs",
  expires_at: new Date(Date.now() + 60000).toISOString(), oldest_quote: null,
  market_ids: ["11", "12", "13"], field_highs: [.4, .3, .4],
  rows: ["Red", "Blue", "Gold", "Green"].map((name, i) => ({
    name, outcome_ids: [1, 2, 3].map(n => String(10 * n + i)),
    probabilities: [[.4, .1, .1], [.25, .3, .1], [.2, .3, .15], [.1, .2, .2]][i],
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

const order = () => Array.from(host.querySelectorAll("tbody th"), th => th.textContent);

it("sorts whole rows, keeps original ties and does not promote a missing favorite", () => {
  const original = JSON.stringify(card);
  act(() => root.render(<ComparisonCard card={card} />));
  expect(order()).toEqual(["Red", "Blue", "Gold", "Green"]);
  sort(2);
  expect(order()).toEqual(["Green", "Gold", "Red", "Blue"]);
  expect(host.querySelector("caption")?.textContent).toContain("#3 at 40%");
  expect(host.querySelector("td:nth-child(4) .leader")).toBeNull();
  expect(Array.from(host.querySelectorAll("tbody tr:first-child a"), a => a.getAttribute("href")))
    .toEqual(["/futures/11", "/futures/12", "/futures/13"]);
  sort(1);
  expect(order()).toEqual(["Blue", "Gold", "Green", "Red"]);
  expect(host.querySelectorAll("td:nth-child(3) .leader")).toHaveLength(2);
  sort(0);
  expect(order()).toEqual(["Red", "Blue", "Gold", "Green"]);
  expect(JSON.stringify(card)).toBe(original);
});

it("reorders updated quotes and resets for a different venue", () => {
  act(() => root.render(<ComparisonCard card={card} />));
  sort(1);
  const updated = { ...card, field_highs: undefined, rows: card.rows.map((row, i) =>
    i ? row : { ...row, probabilities: [.4, .35, .1] }) };
  act(() => root.render(<ComparisonCard card={updated} />));
  expect(order()).toEqual(["Red", "Blue", "Gold", "Green"]);
  expect(host.querySelector("select")?.value).toBe("1");
  expect(host.querySelector(".leader, caption")).toBeNull();
  act(() => root.render(<ComparisonCard card={{ ...card, source: "kalshi" }} />));
  expect(host.querySelector("select")?.value).toBe("0");
});
