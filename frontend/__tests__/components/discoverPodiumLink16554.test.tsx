/** @jest-environment jsdom */

import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Comparison } from "@/components/discover/comparisons/ComparisonCard";
import {
  PodiumLink, PodiumLinkProvider, usePodiumLinks,
} from "@/components/discover/comparisons/PodiumLink";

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
  usePodiumLinks(cards, jump);
  return null;
}

function render(cards?: Comparison[], data: React.ComponentProps<typeof PodiumLink>["market"] = market) {
  act(() => root.render(
    <PodiumLinkProvider>
      {cards && <Rail cards={cards} />}
      <PodiumLink market={data} />
    </PodiumLinkProvider>
  ));
  return host.querySelector("button");
}

it("tracks the actual shelf position as earlier cards expire and clears on unmount", () => {
  const first = podium(["21", "22"]);
  expect(render()).toBeNull();
  const button = render([first, podium()])!;
  expect(button.textContent).toContain("#1, #2 and #3");
  button.click();
  expect(jump).toHaveBeenLastCalledWith(1, true);
  render([podium(["11", "12"])])!.click();
  expect(host.textContent).toContain("#1 and #2");
  expect(jump).toHaveBeenLastCalledWith(0, true);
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
