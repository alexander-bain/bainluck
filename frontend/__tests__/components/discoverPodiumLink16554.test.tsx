/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Comparison } from "@/components/discover/comparisons/ComparisonCard";
import {
  ComparisonLink, ComparisonLinkProvider, useComparisonLinks,
} from "@/components/discover/comparisons/ComparisonLink";

const market = { id: 12, source: "polymarket", source_count: 1, status: "open" };
const jump = jest.fn();
const flags = globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean };
const initial = flags.IS_REACT_ACT_ENVIRONMENT;
const host = document.createElement("div");
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  flags.IS_REACT_ACT_ENVIRONMENT = true;
  root = createRoot(host);
  jump.mockClear();
});
afterEach(() => {
  act(() => root.unmount());
  flags.IS_REACT_ACT_ENVIRONMENT = initial;
  jest.useRealTimers();
});

function podium(ids = ["11", "12", "13"]): Extract<Comparison, { kind: "podium" }> {
  return {
    kind: "podium", source: "polymarket", title: "Chart", market_ids: ids,
    expires_at: new Date(Date.now() + 60000).toISOString(), oldest_quote: null, rows: [],
  };
}

function Rail({ cards }: { cards: Comparison[] }) {
  useComparisonLinks(cards, jump);
  return null;
}

function render(cards?: Comparison[], data: React.ComponentProps<typeof ComparisonLink>["market"] = market) {
  act(() => root.render(
    <ComparisonLinkProvider>
      {cards && <Rail cards={cards} />}
      <ComparisonLink market={data} />
    </ComparisonLinkProvider>
  ));
  return host.querySelector("button");
}

it("tracks the actual shelf position as earlier cards expire and clears on unmount", () => {
  const first = podium(["21", "22"]);
  expect(render()).toBeNull();
  const button = render([first, podium()])!;
  expect(button.textContent).toContain("#1, #2 and #3");
  button.click();
  expect(jump).toHaveBeenLastCalledWith(1, "feed");
  render([podium(["11", "12"])])!.click();
  expect(host.textContent).toContain("#1 and #2");
  expect(jump).toHaveBeenLastCalledWith(0, "feed");
  expect(render()).toBeNull();
});

it("refuses other venues, lookalikes, combined markets and closed singles", () => {
  for (const patch of [
    { source: "kalshi" }, { source: null }, { id: 112 }, { source_count: 2 },
    { status: "settled" }, { resolved: true }, { winner: "Song" },
  ]) expect(render([podium()], { ...market, ...patch })).toBeNull();
});

it("rejects a lone rank, broken siblings and ambiguous joins", () => {
  for (const ids of [["12"], ["12", "12"], ["", "12"], ["11", "12", "13", "14"]]) {
    expect(render([podium(ids)])).toBeNull();
  }
  expect(render([podium(), podium(["2", "12"])])).toBeNull();
  expect(render([{ ...podium(), expires_at: "invalid" }])).toBeNull();
});

it("checks expiry again on tap even before a shelf refresh", () => {
  jest.useFakeTimers();
  const card = podium();
  const button = render([card])!;
  jest.setSystemTime(Date.parse(card.expires_at));
  button.click();
  expect(jump).not.toHaveBeenCalled();
  expect(render([card])).toBeNull();
});

function films(): Extract<Comparison, { kind: "shared_ladder"; method: "peak_quoted_bin" }> {
  return {
    kind: "shared_ladder", measure: "rotten tomatoes score", method: "peak_quoted_bin",
    period: "2030-01", source: "kalshi", expires_at: podium().expires_at, oldest_quote: null,
    axis: [0, 100],
    rows: ["11", "12", "13"].map(market_id => ({
      market_id, name: "Movie " + market_id, low: 80, high: 89, band_probability: .45,
    })),
  };
}

it("matches a film by venue and parent ID even when rank IDs overlap", () => {
  const card = films();
  const cards = [podium(), card];
  for (const row of card.rows) {
    const button = render(cards, { ...market, source: "kalshi", id: Number(row.market_id) })!;
    expect(button.textContent).toBe("Compare movie scores");
    button.click();
    expect(jump).toHaveBeenLastCalledWith(1, "feed");
  }
  expect(render(cards)!.textContent).toContain("#1, #2 and #3");
  expect(render([{ ...card, rows: [card.rows[1]] }], { ...market, source: "kalshi" })).toBeNull();
});

it("links both film columns, never a price cell or an ambiguous contract", () => {
  const card: Comparison = {
    kind: "opening_weekend", source: "polymarket", period: "2030-02",
    market_ids: ["21", "22"], films: ["Moon", "Sun"],
    expires_at: podium().expires_at, oldest_quote: null,
    rows: [{ low: 10, high: 20, probabilities: [.2, .3], outcome_ids: ["12", "13"] }],
  };
  for (const id of [21, 22]) {
    expect(render([card], { ...market, id })!.textContent).toBe("Compare opening weekends");
  }
  expect(render([card])).toBeNull();
  expect(render([card, podium(["21", "23"])], { ...market, id: 21 })).toBeNull();
});

it("keeps separate quarters distinct and refuses duplicate or missing row IDs", () => {
  const quarter = (period: string, ids: string[]): Comparison => ({
    kind: "shared_ladder", source: "kalshi", method: "linear_quartiles", measure: "revenue",
    expires_at: podium().expires_at, period, oldest_quote: null, axis: [0, 100],
    rows: ids.map((market_id, i) => ({ name: "Company " + i, market_id, low: 20, median: 50, high: 70 })),
  });
  const single = { ...market, source: "kalshi" };
  const first = quarter("q1 2030", ["21", "22", "23"]);
  const second = quarter("q2 2030", ["11", "12", "13"]);
  const button = render([first, second], single)!;
  expect(button.textContent).toBe("Compare quarterly revenue");
  button.click();
  expect(jump).toHaveBeenLastCalledWith(1, "feed");
  for (const id of ["12", "", "012", "12.0"]) {
    expect(render([quarter("q2 2030", ["11", "12", id])], single)).toBeNull();
  }
  expect(render([second, films()], single)).toBeNull();
});
